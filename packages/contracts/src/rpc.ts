/**
 * Wire protocol v2 contracts:
 * - Multiplexed bidirectional WebSocket RPC
 * - 48 KiB surrogate-safe frame splitting with virtual Pong keep-alive
 * - 10-domain incremental paginated SidebarFeed
 * - CommandOutputHub out-of-band streaming frames
 * - Bounded thread windows with detach gap pagination
 * - Forward-compatible tagged union decoding
 */

export const WIRE_PROTOCOL_VERSION = 2;

/** Split text WebSocket frames larger than 48 KiB to avoid blocking heartbeats on slow links. */
export const FRAME_SPLIT_THRESHOLD_BYTES = 48 * 1024;
/** Leading marker placed on every non-final split frame part (ASCII RS). */
export const FRAME_PART_PREFIX = '\u001e';

/** Wire budget constants enforced by CI and runtime backpressure guards. */
export const WIRE_BUDGETS = {
  threadColdMaxUserTurns: 10,
  threadColdMaxItems: 75,
  threadColdMaxEncodedBytes: 1024 * 1024,
  threadResumeMaxEvents: 128,
  threadResumeMaxBytes: 1024 * 1024,
  liveCoalesceWindowMs: 50,
  liveStreamMaxItems: 1000,
  liveStreamMaxBytes: 8 * 1024 * 1024,
  commandOutputFrameIntervalMs: 100,
  commandOutputReplaceIntervalMs: 500,
  commandOutputMaxAppendChars: 16 * 1024,
  commandOutputMaxLiveCommands: 64,
  commandOutputMaxFinishedCommands: 16,
  sidebarCoalesceMs: 50,
  sidebarPageMinBytes: 16 * 1024,
  sidebarPageMaxBytes: 256 * 1024,
  sidebarLogMaxRevisions: 256,
  sidebarLogMaxBytes: 2 * 1024 * 1024,
} as const;

export type RpcRequestFrame = {
  t: 'req';
  id: string;
  method: string;
  params?: Record<string, unknown>;
};

export type RpcResponseFrame = {
  t: 'res';
  id: string;
  ok: boolean;
  result?: unknown;
  error?: { code: string; message: string; retryable?: boolean };
};

export type RpcPushFrame = {
  t: 'push';
  sub: string;
  seq: number;
  event: string;
  data: unknown;
};

export type RpcCancelFrame = {
  t: 'cancel';
  id?: string;
  sub?: string;
};

export type RpcPingFrame = { t: 'ping'; ts: number };
export type RpcPongFrame = { t: 'pong'; ts: number; virtual?: boolean };

export type WireRpcFrame =
  | RpcRequestFrame
  | RpcResponseFrame
  | RpcPushFrame
  | RpcCancelFrame
  | RpcPingFrame
  | RpcPongFrame;

export type SidebarFeedDomain =
  | 'host'
  | 'routes'
  | 'projects'
  | 'terminals'
  | 'sessions'
  | 'activity'
  | 'review'
  | 'teams'
  | 'quotas'
  | 'automations';

export interface SidebarDoorbell {
  generation: string;
  revision: number;
  domains: SidebarFeedDomain[];
}

export interface SidebarDomainPatch {
  domain: SidebarFeedDomain;
  upsert?: Record<string, unknown>;
  remove?: string[];
  replace?: Record<string, unknown>;
}

export interface SidebarFeedPage {
  generation: string;
  revision: number;
  kind: 'snapshot' | 'delta';
  patches: SidebarDomainPatch[];
  pageToken: string | null;
}

export type CommandOutputFrame =
  | { kind: 'replace'; text: string; truncated: boolean; overflowed?: boolean; seq: number }
  | { kind: 'append'; text: string; seq: number }
  | { kind: 'settled'; text: string; truncated: boolean; exitCode?: number; ok: boolean }
  | { kind: 'error'; message: string };

export interface ThreadHistoryGap {
  kind: 'gap';
  id: string;
  afterOrdinal: number;
  beforeOrdinal: number;
  omittedCount: number;
}

export interface ForwardCompatUnknown {
  readonly __unknownTag: string;
  readonly raw: Record<string, unknown>;
}

/**
 * Forward-compatible tagged union decoder:
 * Known tags run their strict validator (never masking bugs in known events),
 * while unknown tags from newer servers degrade to a tagged placeholder.
 */
export function decodeForwardCompatUnion<T>(
  value: unknown,
  tagField: string,
  decoders: Readonly<Record<string, (raw: Record<string, unknown>) => T>>,
): T | ForwardCompatUnknown {
  if (!value || typeof value !== 'object' || Array.isArray(value)) {
    throw new Error('Expected object for tagged union');
  }
  const record = value as Record<string, unknown>;
  const tag = record[tagField];
  if (typeof tag !== 'string' || tag.length === 0) {
    throw new Error(`Missing string tag field "${tagField}"`);
  }
  if (Object.prototype.hasOwnProperty.call(decoders, tag)) {
    return decoders[tag](record);
  }
  return { __unknownTag: tag, raw: record };
}

export function isUnknownUnionMember(value: unknown): value is ForwardCompatUnknown {
  return Boolean(
    value &&
      typeof value === 'object' &&
      typeof (value as ForwardCompatUnknown).__unknownTag === 'string',
  );
}

const utf8Encoder = new TextEncoder();

/**
 * Splits a large serialized text frame into chunks bounded by UTF-8 byte length
 * without ever splitting a UTF-16 surrogate pair. Every non-final chunk carries
 * FRAME_PART_PREFIX so receivers buffer and emit a virtual Pong keep-alive.
 */
export function splitWireFrame(
  payload: string,
  maxBytes: number = FRAME_SPLIT_THRESHOLD_BYTES,
): string[] {
  if (maxBytes < 16) throw new Error('maxBytes must be at least 16');
  const totalBytes = utf8Encoder.encode(payload).byteLength;
  if (totalBytes <= maxBytes) return [payload];

  const parts: string[] = [];
  const budgetPerPart = maxBytes - 1; // reserve 1 byte for FRAME_PART_PREFIX
  let offset = 0;

  while (offset < payload.length) {
    let end = offset;
    let bytes = 0;
    while (end < payload.length) {
      const code = payload.charCodeAt(end);
      const isHighSurrogate = code >= 0xd800 && code <= 0xdbff && end + 1 < payload.length;
      const charLen = isHighSurrogate ? 2 : 1;
      const charBytes = isHighSurrogate ? 4 : code <= 0x7f ? 1 : code <= 0x7ff ? 2 : 3;
      if (bytes + charBytes > budgetPerPart && end > offset) break;
      bytes += charBytes;
      end += charLen;
    }
    const slice = payload.slice(offset, end);
    const isLast = end >= payload.length;
    parts.push(isLast ? slice : FRAME_PART_PREFIX + slice);
    offset = end;
  }
  return parts;
}

/** Stateful receiver that reassembles split wire frames with bounded memory. */
export class WireFrameAssembler {
  private readonly chunks: string[] = [];
  private bufferedChars = 0;
  private readonly maxChars: number;

  constructor(maxChars: number = WIRE_BUDGETS.liveStreamMaxBytes) {
    this.maxChars = maxChars;
  }

  /**
   * Feeds one incoming WebSocket text frame.
   * Returns `{ complete: string }` once a full frame is assembled, or
   * `{ complete: null, needVirtualPong: true }` when buffering an intermediate part.
   */
  feed(frame: string): { complete: string | null; needVirtualPong: boolean } {
    if (frame.startsWith(FRAME_PART_PREFIX)) {
      const piece = frame.slice(1);
      this.bufferedChars += piece.length;
      if (this.bufferedChars > this.maxChars) {
        this.reset();
        throw new Error('Split wire frame exceeded max buffer limit');
      }
      this.chunks.push(piece);
      return { complete: null, needVirtualPong: true };
    }
    if (this.chunks.length === 0) {
      return { complete: frame, needVirtualPong: false };
    }
    this.chunks.push(frame);
    const complete = this.chunks.join('');
    this.reset();
    return { complete, needVirtualPong: false };
  }

  reset(): void {
    this.chunks.length = 0;
    this.bufferedChars = 0;
  }
}

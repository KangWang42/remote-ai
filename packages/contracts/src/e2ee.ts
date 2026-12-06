/**
 * Zero-trust E2EE v2 wire contracts for public and self-hosted relays:
 * - X25519 ephemeral + pinned host static public key
 * - 0-RTT HTTP upgrade header handshake (eliminates 2 RTTs on relay connect)
 * - 42-byte logical header bound as AES-256-GCM AAD with deterministic 12-byte IV
 * - Strict monotonic u64 directional counters and anti-downgrade host latch
 */

export const E2EE_PROTOCOL_VERSION = 2;

export type E2eeCipherSuite = 'aes-256-gcm' | 'xsalsa20-poly1305';
export type E2eeDirection = 0 | 1; // 0 = client -> host, 1 = host -> client
export type E2eePayloadKind = 0 | 1; // 0 = UTF-8 JSON text, 1 = binary

export const E2EE_HEADERS = {
  clientHello: 'x-rcli-e2ee-hello',
  hostReady: 'x-rcli-e2ee-ready',
  dataAttached: 'x-rcli-e2ee-attached',
  readyForwarded: 'x-rcli-e2ee-ready-forwarded',
  hostTicket: 'x-rcli-host-data-ticket',
  hostGeneration: 'x-rcli-host-data-generation',
} as const;

export const E2EE_HEADER_MAX_BYTES = 4096;
export const E2EE_LOGICAL_HEADER_BYTES = 42; // 32B sessionId + 1B dir + 1B kind + 8B BE u64 counter
export const E2EE_GCM_IV_BYTES = 12;
export const E2EE_GCM_TAG_BYTES = 16;

export interface E2eeHelloV2 {
  v: 2;
  t: 'e2ee_hello';
  clientEphemeralPubB64: string;
  clientNonceB64: string;
  suites: E2eeCipherSuite[];
  transport: 'direct' | 'relay';
  relaySpaceId?: string;
}

export interface E2eeReadyV2 {
  v: 2;
  t: 'e2ee_ready';
  hostPubB64: string;
  hostEphemeralPubB64: string;
  hostNonceB64: string;
  suite: E2eeCipherSuite;
  transport: 'direct' | 'relay';
  relaySpaceId?: string;
}

export interface E2eeAuthV2 {
  v: 2;
  t: 'e2ee_auth';
  transcriptHashB64: string;
  token?: string;
  devicePubB64?: string;
  deviceSigB64?: string;
}

export interface E2eeAuthenticatedV2 {
  v: 2;
  t: 'e2ee_authenticated';
  transcriptHashB64: string;
  environmentId: string;
  protocolVersion: number;
}

export class E2eeDowngradeError extends Error {
  readonly hostKeyId: string;
  constructor(hostKeyId: string) {
    super(`Refused plaintext/v1 downgrade for E2EE v2-latched host (${hostKeyId})`);
    this.name = 'E2eeDowngradeError';
    this.hostKeyId = hostKeyId;
  }
}

/**
 * Encodes the 42-byte logical frame header used as AEAD AAD:
 * [32B sessionId][1B direction][1B payloadKind][8B big-endian uint64 counter]
 */
export function encodeE2eeLogicalHeader(
  sessionId: Uint8Array,
  direction: E2eeDirection,
  payloadKind: E2eePayloadKind,
  counter: bigint,
): Uint8Array {
  if (sessionId.byteLength !== 32) {
    throw new Error(`sessionId must be 32 bytes, got ${sessionId.byteLength}`);
  }
  if (counter < 0n || counter > 0xffffffffffffffffn) {
    throw new Error('counter out of uint64 range');
  }
  const out = new Uint8Array(E2EE_LOGICAL_HEADER_BYTES);
  out.set(sessionId, 0);
  out[32] = direction;
  out[33] = payloadKind;
  const view = new DataView(out.buffer, out.byteOffset, out.byteLength);
  view.setBigUint64(34, counter, false);
  return out;
}

export function decodeE2eeLogicalHeader(header: Uint8Array): {
  sessionId: Uint8Array;
  direction: E2eeDirection;
  payloadKind: E2eePayloadKind;
  counter: bigint;
} {
  if (header.byteLength !== E2EE_LOGICAL_HEADER_BYTES) {
    throw new Error(`Invalid E2EE header length: ${header.byteLength}`);
  }
  const dir = header[32];
  const kind = header[33];
  if (dir !== 0 && dir !== 1) throw new Error(`Invalid E2EE direction: ${dir}`);
  if (kind !== 0 && kind !== 1) throw new Error(`Invalid E2EE payloadKind: ${kind}`);
  const view = new DataView(header.buffer, header.byteOffset, header.byteLength);
  return {
    sessionId: header.slice(0, 32),
    direction: dir,
    payloadKind: kind,
    counter: view.getBigUint64(34, false),
  };
}

/**
 * Derives the deterministic 12-byte AES-256-GCM IV without per-frame RNG calls:
 * [sessionId[0..2]][v=2][(direction << 1) | payloadKind][8B BE uint64 counter]
 */
export function buildAesGcmIv(
  sessionId: Uint8Array,
  direction: E2eeDirection,
  payloadKind: E2eePayloadKind,
  counter: bigint,
): Uint8Array {
  if (sessionId.byteLength !== 32) {
    throw new Error(`sessionId must be 32 bytes, got ${sessionId.byteLength}`);
  }
  const iv = new Uint8Array(E2EE_GCM_IV_BYTES);
  iv[0] = sessionId[0];
  iv[1] = sessionId[1];
  iv[2] = E2EE_PROTOCOL_VERSION;
  iv[3] = ((direction & 1) << 1) | (payloadKind & 1);
  const view = new DataView(iv.buffer, iv.byteOffset, iv.byteLength);
  view.setBigUint64(4, counter, false);
  return iv;
}

/** Length-prefixed binary transcript builder for deterministic HKDF binding. */
export function buildTranscriptBytes(parts: ReadonlyArray<string | Uint8Array>): Uint8Array {
  const encoder = new TextEncoder();
  const encoded = parts.map((p) => (typeof p === 'string' ? encoder.encode(p) : p));
  let total = 0;
  for (const chunk of encoded) total += 4 + chunk.byteLength;
  const out = new Uint8Array(total);
  const view = new DataView(out.buffer);
  let offset = 0;
  for (const chunk of encoded) {
    view.setUint32(offset, chunk.byteLength, false);
    offset += 4;
    out.set(chunk, offset);
    offset += chunk.byteLength;
  }
  return out;
}

/**
 * Persistent anti-downgrade latch per host public key.
 * Fail-closed when hydration has not completed yet (`isHydrated === false`).
 */
export interface E2eeHostLatchStore {
  isHydrated(): boolean;
  isLatched(hostPubB64: string): boolean;
  latch(hostPubB64: string): void;
}

export function assertNoE2eeDowngrade(
  store: E2eeHostLatchStore,
  hostPubB64: string,
  negotiatedVersion: number,
): void {
  if (negotiatedVersion >= E2EE_PROTOCOL_VERSION) return;
  if (!store.isHydrated() || store.isLatched(hostPubB64)) {
    throw new E2eeDowngradeError(hostPubB64.slice(0, 12));
  }
}

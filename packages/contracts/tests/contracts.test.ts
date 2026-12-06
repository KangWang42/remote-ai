import assert from 'node:assert/strict';
import test from 'node:test';
import {
  AGENT_ATTENTION_PRIORITY,
  isActionTodoState,
  rollupAttentionState,
  supportsStructuredChat,
  TOOL_CATALOG_V2,
} from '../src/capabilities.ts';
import {
  FRAME_PART_PREFIX,
  WireFrameAssembler,
  decodeForwardCompatUnion,
  isUnknownUnionMember,
  splitWireFrame,
} from '../src/rpc.ts';
import {
  E2eeDowngradeError,
  assertNoE2eeDowngrade,
  buildAesGcmIv,
  buildTranscriptBytes,
  decodeE2eeLogicalHeader,
  encodeE2eeLogicalHeader,
} from '../src/e2ee.ts';
import { CONSOLE_ROUTE_GRANTS, evaluateRouteGrants } from '../src/grants.ts';
import { formatReviewNotesForAgent } from '../src/review.ts';

test('capabilities: 11-state rollup picks highest urgency and protects action todos', () => {
  assert.equal(rollupAttentionState(['idle', 'done', 'working']), 'working');
  assert.equal(rollupAttentionState(['working', 'failed', 'permission']), 'permission');
  assert.equal(rollupAttentionState(['monitoring', 'waiting', 'blocked']), 'waiting');
  assert.equal(isActionTodoState('permission'), true);
  assert.equal(isActionTodoState('waiting'), true);
  assert.equal(isActionTodoState('done'), false);
  assert.equal(AGENT_ATTENTION_PRIORITY.waiting < AGENT_ATTENTION_PRIORITY.working, true);
  assert.equal(supportsStructuredChat('claude', ['chat']), true);
  assert.equal(supportsStructuredChat('agy', ['chat']), false);
  assert.equal(supportsStructuredChat('agy', ['chat', 'chat-agy']), true);
  assert.equal(TOOL_CATALOG_V2.codex.capabilities.steering, true);
  assert.equal(TOOL_CATALOG_V2.claude.capabilities.steering, false);
});

test('rpc: splitWireFrame preserves surrogate pairs and WireFrameAssembler reassembles with virtual pong', () => {
  const emoji = '🚀'; // 4 UTF-8 bytes, 2 UTF-16 code units
  const payload = '头部' + emoji.repeat(40) + '尾部';
  const parts = splitWireFrame(payload, 32);
  assert.ok(parts.length > 4);
  for (let i = 0; i < parts.length; i++) {
    const part = parts[i];
    if (i < parts.length - 1) {
      assert.ok(part.startsWith(FRAME_PART_PREFIX));
    } else {
      assert.ok(!part.startsWith(FRAME_PART_PREFIX));
    }
    const bytes = new TextEncoder().encode(part).byteLength;
    assert.ok(bytes <= 32, `part ${i} exceeded 32 bytes (${bytes})`);
    // No unpaired high/low surrogates
    for (let j = 0; j < part.length; j++) {
      const code = part.charCodeAt(j);
      if (code >= 0xd800 && code <= 0xdbff) {
        const next = part.charCodeAt(j + 1);
        assert.ok(next >= 0xdc00 && next <= 0xdfff, 'unpaired high surrogate');
        j++;
      }
    }
  }

  const assembler = new WireFrameAssembler();
  let assembled: string | null = null;
  let pongCount = 0;
  for (const part of parts) {
    const res = assembler.feed(part);
    if (res.needVirtualPong) pongCount++;
    if (res.complete !== null) assembled = res.complete;
  }
  assert.equal(pongCount, parts.length - 1);
  assert.equal(assembled, payload);
});

test('rpc: forward-compatible union decodes known strictly and degrades unknown safely', () => {
  const decoders = {
    ping: (raw: Record<string, unknown>) => {
      if (typeof raw.ts !== 'number') throw new Error('bad ts');
      return { t: 'ping' as const, ts: raw.ts };
    },
  };
  const ok = decodeForwardCompatUnion({ t: 'ping', ts: 42 }, 't', decoders);
  assert.equal(isUnknownUnionMember(ok), false);
  assert.deepEqual(ok, { t: 'ping', ts: 42 });

  assert.throws(() => decodeForwardCompatUnion({ t: 'ping', ts: 'nope' }, 't', decoders), /bad ts/);

  const unknown = decodeForwardCompatUnion({ t: 'future_event_v3', x: 1 }, 't', decoders);
  assert.equal(isUnknownUnionMember(unknown), true);
  if (isUnknownUnionMember(unknown)) {
    assert.equal(unknown.__unknownTag, 'future_event_v3');
  }
});

test('e2ee: 42-byte header round-trip, deterministic IV, transcript, and fail-closed anti-downgrade', () => {
  const sid = new Uint8Array(32);
  for (let i = 0; i < 32; i++) sid[i] = i + 1;
  const header = encodeE2eeLogicalHeader(sid, 1, 0, 0x0102030405060708n);
  assert.equal(header.byteLength, 42);
  const decoded = decodeE2eeLogicalHeader(header);
  assert.deepEqual(decoded.sessionId, sid);
  assert.equal(decoded.direction, 1);
  assert.equal(decoded.payloadKind, 0);
  assert.equal(decoded.counter, 0x0102030405060708n);

  const iv = buildAesGcmIv(sid, 1, 0, 9n);
  assert.equal(iv.byteLength, 12);
  assert.equal(iv[0], 1);
  assert.equal(iv[1], 2);
  assert.equal(iv[2], 2);
  assert.equal(iv[3], 2); // (1 << 1) | 0

  const transcript = buildTranscriptBytes(['remote-ai/e2ee/v2', new Uint8Array([9, 8])]);
  assert.equal(transcript.byteLength, 4 + 17 + 4 + 2);

  // Unhydrated store fails closed on downgrade attempts
  const unhydrated = { isHydrated: () => false, isLatched: () => false, latch: () => {} };
  assert.throws(() => assertNoE2eeDowngrade(unhydrated, 'hostPubKey123456', 1), E2eeDowngradeError);
  assert.doesNotThrow(() => assertNoE2eeDowngrade(unhydrated, 'hostPubKey123456', 2));

  // Hydrated + latched host rejects downgrade
  const seen = new Set<string>();
  const hydrated = {
    isHydrated: () => true,
    isLatched: (k: string) => seen.has(k),
    latch: (k: string) => { seen.add(k); },
  };
  assert.doesNotThrow(() => assertNoE2eeDowngrade(hydrated, 'hostPubKey123456', 1));
  hydrated.latch('hostPubKey123456');
  assert.throws(() => assertNoE2eeDowngrade(hydrated, 'hostPubKey123456', 1), E2eeDowngradeError);
});

test('grants & review: declarative grants and structured review formatting', () => {
  const res = evaluateRouteGrants({ grants: ['native.haptics', 'native.clipboard'] }, CONSOLE_ROUTE_GRANTS[1]);
  assert.equal(res.allowed, true);
  assert.deepEqual(res.activeOptional, ['native.clipboard', 'native.haptics']);

  const prompt = formatReviewNotesForAgent([
    {
      id: '1',
      project: 'demo',
      worktree: '',
      filePath: 'src/a.ts',
      lineNumber: 20,
      startLine: 15,
      source: 'diff',
      intent: 'fix',
      body: '空指针保护缺失',
      createdAt: 1,
    },
    {
      id: '2',
      project: 'demo',
      worktree: '',
      filePath: 'src/a.ts',
      lineNumber: 5,
      source: 'diff',
      intent: 'change',
      body: '已发过的不再重复',
      createdAt: 2,
      sentAt: 100,
    },
  ]);
  assert.ok(prompt.includes('### `src/a.ts`'));
  assert.ok(prompt.includes('L15-L20 [修复]'));
  assert.ok(!prompt.includes('已发过的不再重复'));
});

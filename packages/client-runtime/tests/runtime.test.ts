import test from 'node:test';
import assert from 'node:assert/strict';

import {
  E2eeDowngradeError,
  assertNoE2eeDowngrade,
  splitWireFrame,
  type E2eeHostLatchStore,
} from '../../contracts/src/index.ts';
import {
  ConnectionSupervisor,
  CrossTabDraftStore,
  E2eeV2Session,
  MultiHostRegistry,
  OfflineThreadOutbox,
  RpcClientV2,
  SidebarFeedClient,
  ThreeTierStreamStore,
  WorkingExitGraceTracker,
  generateX25519KeyPair,
  mergeDraftMap,
  type RpcWebSocketLike,
  type SupervisorClock,
  type TransportHandle,
} from '../src/index.ts';

function createMemoryLatchStore(hydrated = true): E2eeHostLatchStore & { setHydrated(v: boolean): void } {
  const latched = new Set<string>();
  let ready = hydrated;
  return {
    isHydrated: () => ready,
    setHydrated: (v: boolean) => { ready = v; },
    isLatched: (pub: string) => latched.has(pub),
    latch: (pub: string) => { latched.add(pub); },
  };
}

test('E2eeV2Session round-trip, tamper, replay, direction confusion, MITM & anti-downgrade latch', async () => {
  const hostStatic = await generateX25519KeyPair();
  const hostEph = await generateX25519KeyPair();
  const clientEph = await generateX25519KeyPair();
  const attackerStatic = await generateX25519KeyPair();
  const latch = createMemoryLatchStore(true);

  const client = await E2eeV2Session.derive({
    role: 'client',
    myEphemeral: clientEph,
    peerEphemeralPubB64: hostEph.publicKeyB64,
    pinnedHostPubB64: hostStatic.publicKeyB64,
    clientNonceB64: 'client-nonce-1',
    hostNonceB64: 'host-nonce-1',
    transport: 'relay',
    relaySpaceId: '0123456789abcdef0123',
    latchStore: latch,
  });

  const host = await E2eeV2Session.derive({
    role: 'host',
    myEphemeral: hostEph,
    peerEphemeralPubB64: clientEph.publicKeyB64,
    hostStaticKey: hostStatic,
    pinnedHostPubB64: hostStatic.publicKeyB64,
    clientNonceB64: 'client-nonce-1',
    hostNonceB64: 'host-nonce-1',
    transport: 'relay',
    relaySpaceId: '0123456789abcdef0123',
  });

  assert.equal(client.transcriptHashB64, host.transcriptHashB64);
  assert.equal(latch.isLatched(hostStatic.publicKeyB64), true);

  // Bidirectional encrypt / decrypt
  const msg1 = new TextEncoder().encode('hello from phone -> desktop');
  const ct1 = await client.encryptFrame(msg1, 0);
  const pt1 = await host.decryptFrame(ct1, 0);
  assert.equal(new TextDecoder().decode(pt1), 'hello from phone -> desktop');

  const msg2 = new TextEncoder().encode('hello from desktop -> phone');
  const ct2 = await host.encryptFrame(msg2, 1);
  const pt2 = await client.decryptFrame(ct2, 1);
  assert.equal(new TextDecoder().decode(pt2), 'hello from desktop -> phone');

  // Replay rejected
  await assert.rejects(() => host.decryptFrame(ct1, 0));

  // Direction confusion rejected (client decrypting its own frame)
  const ct3 = await client.encryptFrame(new TextEncoder().encode('dir-test'), 0);
  await assert.rejects(() => client.decryptFrame(ct3, 0));

  // Payload kind mismatch rejected
  await assert.rejects(() => host.decryptFrame(ct3, 2));

  // Tampered ciphertext rejected
  const tampered = ct3.slice();
  tampered[tampered.length - 1] ^= 0x01;
  await assert.rejects(() => host.decryptFrame(tampered, 0));

  // Reorder rejected (skip counter 1, send counter 2 first)
  const ct4 = await client.encryptFrame(new TextEncoder().encode('frame-2'), 0);
  await assert.rejects(() => host.decryptFrame(ct4, 0));
  // Valid counter 1 still works after failed attempts did not advance inboundCounter
  const pt3 = await host.decryptFrame(ct3, 0);
  assert.equal(new TextDecoder().decode(pt3), 'dir-test');
  const pt4 = await host.decryptFrame(ct4, 0);
  assert.equal(new TextDecoder().decode(pt4), 'frame-2');

  // Pinned host key MITM rejected
  assert.throws(() =>
    E2eeV2Session.assertPinnedReady(
      {
        v: 2,
        t: 'e2ee_ready',
        hostPubB64: attackerStatic.publicKeyB64,
        hostEphPubB64: hostEph.publicKeyB64,
        hostNonceB64: 'n',
        transport: 'relay',
        transcriptHashB64: host.transcriptHashB64,
      },
      hostStatic.publicKeyB64,
      'relay',
    ),
  );

  // Anti-downgrade latch refuses plaintext / v1 once host is latched
  assert.throws(() => assertNoE2eeDowngrade(latch, hostStatic.publicKeyB64, null), E2eeDowngradeError);
  assert.throws(() => assertNoE2eeDowngrade(latch, hostStatic.publicKeyB64, 1), E2eeDowngradeError);

  // Fail-closed before hydration completes
  const unhydrated = createMemoryLatchStore(false);
  assert.throws(() => assertNoE2eeDowngrade(unhydrated, hostStatic.publicKeyB64, null), E2eeDowngradeError);
});

test('ConnectionSupervisor 150ms foreground dual-race replacement & route upgrade cooldown', async () => {
  let now = 1000;
  let timerSeq = 0;
  const timers = new Map<number, { at: number; fn: () => void }>();
  const clock: SupervisorClock = {
    now: () => now,
    setTimeout: (fn, ms) => {
      const id = ++timerSeq;
      timers.set(id, { at: now + ms, fn });
      return id as unknown as ReturnType<typeof setTimeout>;
    },
    clearTimeout: (id) => {
      timers.delete(id as unknown as number);
    },
  };
  const advance = async (ms: number) => {
    now += ms;
    const due = Array.from(timers.entries())
      .filter(([, t]) => t.at <= now)
      .sort((a, b) => a[1].at - b[1].at);
    for (const [id, t] of due) {
      timers.delete(id);
      t.fn();
    }
    await Promise.resolve();
    await Promise.resolve();
  };

  let closedIds: string[] = [];
  let dialCount = 0;
  const routes = [
    { kind: 'lan', url: 'http://192.168.1.5:18080', priority: 1 },
    { kind: 'public', url: 'https://relay.example.com/c/abc', priority: 5 },
  ];

  const sup = new ConnectionSupervisor({
    environmentId: 'env-1',
    routes: () => routes,
    clock,
    dial: async (route): Promise<TransportHandle> => {
      dialCount += 1;
      const id = `h-${dialCount}`;
      return {
        id,
        routeUrl: route.url,
        probe: () => new Promise<boolean>(() => {
          // Intentionally hung half-open TCP socket
        }),
        close: () => {
          closedIds.push(id);
        },
      };
    },
  });

  // Initial connect succeeds on route[0] (lan)
  await sup.connect();
  assert.equal(sup.state.phase, 'connected');
  assert.equal(sup.state.routeUrl, 'http://192.168.1.5:18080');

  // Foreground revive on hung probe: at 150ms replacement dials and wins
  const revivePromise = sup.reviveOnForeground();
  await advance(149);
  assert.equal(dialCount, 1);
  await advance(1);
  const outcome = await revivePromise;
  assert.equal(outcome, 'replaced');
  assert.equal(dialCount, 2);
  assert.deepEqual(closedIds, ['h-1']);

  // Route upgrade respects cooldown when already on higher priority
  const upgradedSame = await sup.tryUpgradeRoute(async () => true);
  assert.equal(upgradedSame, false);
  sup.dispose();
});

test('SidebarFeedClient atomic multi-page install preserves unchanged entry object identity', () => {
  const client = new SidebarFeedClient();
  let notifications = 0;
  client.subscribe(() => { notifications += 1; });

  // Page 1 of 2 -> must buffer without notifying listeners
  const committed1 = client.ingestPage({
    kind: 'snapshot',
    generation: 'gen-1',
    revision: 5,
    pageToken: 'tok-2',
    patches: [{ domain: 'projects', replace: { p1: { name: 'Alpha', dirty: 0 } } }],
  });
  assert.equal(committed1, false);
  assert.equal(notifications, 0);

  // Page 2 of 2 -> commits atomically
  const committed2 = client.ingestPage({
    kind: 'snapshot',
    generation: 'gen-1',
    revision: 5,
    pageToken: null,
    patches: [{ domain: 'sessions', replace: { s1: { title: 'Fix bug', state: 'working' } } }],
  });
  assert.equal(committed2, true);
  assert.equal(notifications, 1);

  const p1Ref = client.state.projects.p1;
  const s1Ref = client.state.sessions.s1;

  // Delta with identical canonical JSON for p1 + new s2 -> p1 keeps exact object reference
  const committed3 = client.ingestPage({
    kind: 'delta',
    generation: 'gen-1',
    revision: 6,
    pageToken: null,
    patches: [
      { domain: 'projects', upsert: { p1: { dirty: 0, name: 'Alpha' } } },
      { domain: 'sessions', upsert: { s2: { title: 'Review PR', state: 'waiting' } } },
    ],
  });
  assert.equal(committed3, true);
  assert.equal(client.state.projects.p1, p1Ref);
  assert.equal(client.state.sessions.s1, s1Ref);
  assert.ok(client.state.sessions.s2);
  assert.equal(notifications, 2);
});

test('MultiHostRegistry & WorkingExitGraceTracker sort urgency and pierce grace on action todos', () => {
  const reg = new MultiHostRegistry();
  reg.upsertHost({ id: 'h1', name: 'Office', baseUrl: 'http://a', environmentId: 'e1', online: true, enabled: true });
  reg.upsertHost({ id: 'h2', name: 'Home', baseUrl: 'http://b', environmentId: 'e2', online: true, enabled: true });

  reg.setHostThreads('h1', [
    { hostId: 'h1', hostName: 'Office', key: 'k1', title: 'Done task', tool: 'claude', project: 'p', attention: 'done', unread: true, updatedAt: 300, preview: '' },
    { hostId: 'h1', hostName: 'Office', key: 'k2', title: 'Running', tool: 'codex', project: 'p', attention: 'working', unread: false, updatedAt: 200, preview: '' },
  ]);
  reg.setHostThreads('h2', [
    { hostId: 'h2', hostName: 'Home', key: 'k3', title: 'Approve bash', tool: 'claude', project: 'p', attention: 'permission', unread: true, updatedAt: 100, preview: '' },
  ]);

  const sorted = reg.aggregatedThreads();
  assert.deepEqual(sorted.map((t) => t.key), ['k3', 'k2', 'k1']);
  const counts = reg.attentionCounts();
  assert.equal(counts.todos, 1);
  assert.equal(counts.news, 1);
  assert.equal(counts.working, 1);
  assert.equal(counts.highest, 'permission');

  const grace = new WorkingExitGraceTracker(2000);
  assert.equal(grace.classifyShelf('t1', 'working', 1000), 'working');
  assert.equal(grace.classifyShelf('t1', 'done', 2500), 'working'); // inside 2000ms grace
  assert.equal(grace.classifyShelf('t1', 'done', 3001), 'other'); // grace expired
  assert.equal(grace.classifyShelf('t2', 'working', 1000), 'working');
  assert.equal(grace.classifyShelf('t2', 'permission', 1100), 'needs_you'); // pierces grace immediately!
});

test('CrossTabDraftStore 3-way merge & OfflineThreadOutbox ordered drain', async () => {
  const backing = new Map<string, string>();
  const storage = {
    getItem: (k: string) => backing.get(k) ?? null,
    setItem: (k: string, v: string) => { backing.set(k, v); },
  };

  assert.deepEqual(
    mergeDraftMap({ a: 'tab2-edit', b: 'old' }, { a: 'old', b: 'old' }, { a: 'old', b: 'tab1-edit' }),
    { a: 'tab2-edit', b: 'tab1-edit' },
  );

  const tab1 = new CrossTabDraftStore('drafts', storage);
  const tab2 = new CrossTabDraftStore('drafts', storage);
  tab1.set('thread-1', 'hello from tab 1');
  tab2.set('thread-2', 'hello from tab 2');

  const tab3 = new CrossTabDraftStore('drafts', storage);
  assert.equal(tab3.get('thread-1'), 'hello from tab 1');
  assert.equal(tab3.get('thread-2'), 'hello from tab 2');

  const outbox = new OfflineThreadOutbox();
  outbox.enqueue({ id: 'o1', threadKey: 't1', text: 'first', attachments: [], createdAt: 1 });
  outbox.enqueue({ id: 'o2', threadKey: 't1', text: 'second', attachments: [], createdAt: 2 });

  // While offline, drain does nothing
  const offlineRes = await outbox.drainWhenLive(false, async () => {});
  assert.equal(offlineRes.delivered, 0);
  assert.equal(offlineRes.remaining, 2);

  // Once live, drains in strict FIFO order
  const sent: string[] = [];
  const liveRes = await outbox.drainWhenLive(true, async (entry) => {
    sent.push(entry.text);
  });
  assert.equal(liveRes.delivered, 2);
  assert.equal(liveRes.remaining, 0);
  assert.deepEqual(sent, ['first', 'second']);
});

test('ThreeTierStreamStore isolates streaming text deltas to Tier 3 leaf only', () => {
  const store = new ThreeTierStreamStore();
  let shellCalls = 0;
  let structCalls = 0;
  let item1Calls = 0;
  let item2Calls = 0;

  store.subscribeShell(() => { shellCalls += 1; });
  store.subscribeStructure('t1', () => { structCalls += 1; });
  store.subscribeItemText('t1', 'msg-1', () => { item1Calls += 1; });
  store.subscribeItemText('t1', 'msg-2', () => { item2Calls += 1; });

  store.appendItemText('t1', 'msg-1', 'Hello ');
  store.appendItemText('t1', 'msg-1', 'world');

  assert.equal(store.getItemText('t1', 'msg-1'), 'Hello world');
  assert.equal(shellCalls, 0);
  assert.equal(structCalls, 0);
  assert.equal(item1Calls, 2);
  assert.equal(item2Calls, 0);

  store.notifyStructureChanged('t1');
  assert.equal(structCalls, 1);
  assert.equal(shellCalls, 0);
});

test('RpcClientV2 handles split frames, virtual Pong, concurrent calls & push subscriptions', async () => {
  const sentFrames: string[] = [];
  let sock!: RpcWebSocketLike & { readyState: number };
  const client = new RpcClientV2('ws://mock/api/rpc/ws', () => {
    sock = {
      readyState: 0,
      send: (d: string) => { sentFrames.push(d); },
      close: () => { sock.readyState = 3; },
      onopen: null,
      onmessage: null,
      onerror: null,
      onclose: null,
    };
    queueMicrotask(() => {
      sock.readyState = 1;
      sock.onopen?.({});
    });
    return sock;
  });

  const callPromise = client.call<{ ok: boolean; big: string }>('overview.get', { n: 1 });
  await new Promise((r) => setTimeout(r, 10));
  assert.equal(sentFrames.length, 1);
  const req = JSON.parse(sentFrames[0]);
  assert.equal(req.t, 'req');
  assert.equal(req.method, 'overview.get');

  // Deliver a large response split across multiple 48 KiB wire chunks to verify virtual Pong + reassembly
  const bigStr = 'x'.repeat(60 * 1024);
  const resPayload = JSON.stringify({ t: 'res', id: req.id, ok: true, result: { ok: true, big: bigStr } });
  const parts = splitWireFrame(resPayload);
  assert.ok(parts.length >= 2);
  for (const p of parts) {
    sock.onmessage?.({ data: p });
  }
  const res = await callPromise;
  assert.equal(res.ok, true);
  assert.equal(res.big.length, bigStr.length);
  // Virtual pong emitted for non-final chunks
  const pongs = sentFrames.map((f) => JSON.parse(f)).filter((f) => f.t === 'pong' && f.virtual === true);
  assert.ok(pongs.length >= 1);

  client.close();
});

test('RpcClientV2 auto-reconnects, sends fresh cursor via getParams, replays initial, and avoids duplicate subscribe', async () => {
  const sockets: Array<RpcWebSocketLike & { readyState: number; sent: Array<Record<string, unknown>> }> = [];
  const client = new RpcClientV2(
    'ws://mock/api/rpc/ws',
    () => {
      const sock: RpcWebSocketLike & { readyState: number; sent: Array<Record<string, unknown>> } = {
        readyState: 0,
        sent: [],
        send: (d: string) => {
          const parsed = JSON.parse(d) as Record<string, unknown>;
          sock.sent.push(parsed);
          if (parsed.t === 'req' && parsed.method === 'thread.subscribe') {
            const params = parsed.params as Record<string, unknown>;
            const reqAfter = Number(params.after || 0);
            queueMicrotask(() => {
              const chunks =
                reqAfter === 0
                  ? [{ seq: 1, data: '{"t":"item","kind":"step","name":"shell"}\n' }]
                  : [{ seq: 3, data: '{"t":"state","state":"idle"}\n' }];
              sock.onmessage?.({
                data: JSON.stringify({
                  t: 'res',
                  id: parsed.id,
                  ok: true,
                  result: { sub: params.sub, initial: { chunks, after: chunks[chunks.length - 1].seq } },
                }),
              });
            });
          }
        },
        close: () => {
          sock.readyState = 3;
          sock.onclose?.({});
        },
        onopen: null,
        onmessage: null,
        onerror: null,
        onclose: null,
      };
      sockets.push(sock);
      queueMicrotask(() => {
        sock.readyState = 1;
        sock.onopen?.({});
      });
      return sock;
    },
    { reconnectBaseMs: 25, reconnectMaxMs: 50, heartbeatIntervalMs: 60_000 },
  );

  let cursor = 0;
  const receivedSeqs: number[] = [];
  const apply = (payload: any) => {
    for (const c of payload?.chunks || []) {
      receivedSeqs.push(c.seq);
      cursor = Math.max(cursor, c.seq);
    }
  };

  const sub = await client.subscribe<{ sub: string; initial: any }>(
    'th-1',
    'thread.subscribe',
    { terminal: 'term-1', after: 0 },
    (frame) => apply(frame.data),
    {
      getParams: () => ({ terminal: 'term-1', after: cursor }),
      onResubscribed: (res) => apply(res.initial),
    },
  );
  apply(sub.initial.initial);

  // Initial open must NOT send a duplicate subscribe request!
  assert.equal(sockets.length, 1);
  assert.equal(sockets[0].sent.filter((f) => f.method === 'thread.subscribe').length, 1);
  assert.deepEqual(receivedSeqs, [1]);

  // Receive live push seq=2 while connected.
  sockets[0].onmessage?.({
    data: JSON.stringify({ t: 'push', sub: 'th-1', seq: 1, event: 'thread.update', data: { chunks: [{ seq: 2, data: '{"t":"done"}\n' }], after: 2 } }),
  });
  assert.equal(cursor, 2);

  // Drop socket #1 -> client must automatically reconnect with fresh `after: 2` and replay `initial` (seq=3)!
  sockets[0].readyState = 3;
  sockets[0].onclose?.({});

  await new Promise((r) => setTimeout(r, 90));
  assert.equal(sockets.length, 2);
  const resubReq = sockets[1].sent.find((f) => f.method === 'thread.subscribe') as any;
  assert.ok(resubReq, 'expected automatic re-subscribe on replacement socket');
  assert.equal(resubReq.params.after, 2);
  assert.deepEqual(receivedSeqs, [1, 2, 3]);

  sub.unsubscribe();
  client.close();
});

test('RpcClientV2 resetAvailability recovers WS RPC after cold-start network failure', async () => {
  let attempt = 0;
  const client = new RpcClientV2(
    'ws://127.0.0.1/api/rpc/ws',
    () => {
      attempt += 1;
      const failNow = attempt === 1;
      const sock: RpcWebSocketLike = {
        readyState: 0,
        onopen: null,
        onmessage: null,
        onerror: null,
        onclose: null,
        send(raw: string) {
          const f = JSON.parse(raw);
          if (f.t === 'req') {
            queueMicrotask(() => {
              sock.onmessage?.({ data: JSON.stringify({ t: 'res', id: f.id, ok: true, result: { pong: true } }) });
            });
          }
        },
        close() {
          (sock as any).readyState = 3;
          sock.onclose?.({});
        },
      };
      queueMicrotask(() => {
        if (failNow) {
          sock.onerror?.({});
          (sock as any).readyState = 3;
          sock.onclose?.({});
        } else {
          (sock as any).readyState = 1;
          sock.onopen?.({});
        }
      });
      return sock;
    },
  );

  await assert.rejects(() => client.call('sidebar.read', {}));
  assert.equal(client.isAvailable, false, 'cold-start failure temporarily marks WS unavailable');

  client.resetAvailability();
  assert.equal(client.isAvailable, true, 'resetAvailability re-enables WS probing after network recovers');
  const res = await client.call<{ pong: boolean }>('sidebar.read', {});
  assert.deepEqual(res, { pong: true });
  client.close();
});

test('ThreeTierStreamStore enforces bounded LRU eviction without dropping subscribed active items', () => {
  const store = new ThreeTierStreamStore(8);
  let activeUpdates = 0;
  const unsub = store.subscribeItemText('th-active', 'm0', () => {
    activeUpdates += 1;
  });
  store.setItemText('th-active', 'm0', 'keep-me');
  assert.equal(activeUpdates, 1);

  for (let i = 1; i <= 20; i++) {
    store.setItemText(`th-${i}`, `m${i}`, `payload-${i}`);
  }
  assert.equal(store.itemCount, 8, 'unsubscribed historical streaming items must be evicted to stay bounded');
  assert.equal(store.getItemText('th-active', 'm0'), 'keep-me', 'subscribed live item must not be evicted');
  assert.equal(store.getItemText('th-1', 'm1'), '', 'oldest unsubscribed item must be evicted');
  assert.equal(store.getItemText('th-20', 'm20'), 'payload-20', 'most recent item must be retained');
  unsub();
  store.clearThread('th-active');
  assert.equal(store.getItemText('th-active', 'm0'), '');
});

test('RpcClientV2 kickReconnect probes and evicts half-open zombie socket to recover subscriptions', async () => {
  let socketCount = 0;
  let zombieClosedCode = 0;
  const resubscribedSeqs: number[] = [];

  const client = new RpcClientV2(
    'ws://127.0.0.1/api/rpc/ws',
    () => {
      socketCount += 1;
      const isZombie = socketCount === 1;
      let dropped = false;
      const sock: RpcWebSocketLike = {
        readyState: 1,
        onopen: null,
        onmessage: null,
        onerror: null,
        onclose: null,
        send(raw: string) {
          const f = JSON.parse(raw);
          if (isZombie && f.t === 'ping') {
            // Simulate half-open TCP zombie: ping disappears silently.
            dropped = true;
            return;
          }
          if (f.t === 'req' && f.method === 'thread.subscribe') {
            queueMicrotask(() => {
              sock.onmessage?.({
                data: JSON.stringify({
                  t: 'res',
                  id: f.id,
                  ok: true,
                  result: {
                    sub: f.params.sub,
                    initial: { chunks: [{ seq: isZombie ? 1 : 2, data: '{"t":"more"}\n' }], after: isZombie ? 1 : 2 },
                  },
                }),
              });
            });
          }
        },
        close(code?: number) {
          if (isZombie) zombieClosedCode = code || 0;
          (sock as any).readyState = 3;
          sock.onclose?.({});
        },
      };
      queueMicrotask(() => sock.onopen?.({}));
      return sock;
    },
    { reconnectBaseMs: 20, reconnectMaxMs: 40, livenessProbeMs: 40 },
  );

  let cursor = 0;
  const sub = await client.subscribe<{ sub: string; initial: any }>(
    'th-z',
    'thread.subscribe',
    { terminal: 'term-z', after: 0 },
    () => {},
    {
      getParams: () => ({ terminal: 'term-z', after: cursor }),
      onResubscribed: (res) => {
        for (const c of res?.initial?.chunks || []) {
          resubscribedSeqs.push(c.seq);
          cursor = Math.max(cursor, c.seq);
        }
      },
    },
  );
  cursor = sub.initial.initial.after;
  assert.equal(socketCount, 1);

  // Trigger kickReconnect while socket #1 looks OPEN (half-open zombie) -> must probe, close with 4001, and catch up!
  client.kickReconnect();
  await new Promise((r) => setTimeout(r, 140));
  assert.equal(zombieClosedCode, 4001, 'half-open zombie socket must be closed by liveness probe');
  assert.equal(socketCount, 2, 'must open replacement socket after evicting zombie');
  assert.deepEqual(resubscribedSeqs, [2], 'replacement socket must replay missed chunks');

  sub.unsubscribe();
  client.close();
});

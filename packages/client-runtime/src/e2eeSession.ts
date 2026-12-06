import {
  E2EE_GCM_IV_BYTES,
  E2EE_PROTOCOL_VERSION,
  assertNoE2eeDowngrade,
  buildAesGcmIv,
  buildTranscriptBytes,
  encodeE2eeLogicalHeader,
  type E2eeDirection,
  type E2eeHostLatchStore,
  type E2eePayloadKind,
  type E2eeReadyV2,
} from '../../contracts/src/e2ee.ts';

function toBase64Url(bytes: Uint8Array): string {
  let bin = '';
  for (let i = 0; i < bytes.length; i++) bin += String.fromCharCode(bytes[i]);
  return btoa(bin).replace(/\+/g, '-').replace(/\//g, '_').replace(/=+$/g, '');
}

function fromBase64Url(str: string): Uint8Array {
  const norm = str.replace(/-/g, '+').replace(/_/g, '/');
  const padded = norm + '='.repeat((4 - (norm.length % 4)) % 4);
  const bin = atob(padded);
  const out = new Uint8Array(bin.length);
  for (let i = 0; i < bin.length; i++) out[i] = bin.charCodeAt(i);
  return out;
}

function equalBytes(a: Uint8Array, b: Uint8Array): boolean {
  if (a.byteLength !== b.byteLength) return false;
  let diff = 0;
  for (let i = 0; i < a.byteLength; i++) diff |= a[i] ^ b[i];
  return diff === 0;
}

export interface E2eeKeyPair {
  publicKeyRaw: Uint8Array;
  publicKeyB64: string;
  privateKey: CryptoKey;
}

export async function generateX25519KeyPair(): Promise<E2eeKeyPair> {
  const pair = (await crypto.subtle.generateKey({ name: 'X25519' }, true, ['deriveBits'])) as CryptoKeyPair;
  const raw = new Uint8Array(await crypto.subtle.exportKey('raw', pair.publicKey));
  return { publicKeyRaw: raw, publicKeyB64: toBase64Url(raw), privateKey: pair.privateKey };
}

async function deriveSharedBits(privateKey: CryptoKey, peerPublicRaw: Uint8Array): Promise<Uint8Array> {
  const peerKey = await crypto.subtle.importKey('raw', peerPublicRaw as BufferSource, { name: 'X25519' }, false, []);
  const bits = await crypto.subtle.deriveBits({ name: 'X25519', public: peerKey }, privateKey, 256);
  return new Uint8Array(bits);
}

/**
 * Zero-trust E2EE v2 session built purely on WebCrypto (zero dependencies across browser, WebView2 & Node 24):
 * - X25519 ephemeral + pinned static host key agreement (dual DH: ee || es)
 * - HKDF-SHA256 deriving directional AES-256-GCM keys, 32B sessionId, and 32B transcriptHash
 * - 42B logical header bound as AEAD AAD + deterministic 12B IV + strict monotonic u64 directional counters
 */
export class E2eeV2Session {
  readonly sessionId: Uint8Array;
  readonly transcriptHashB64: string;
  private readonly sendKey: CryptoKey;
  private readonly recvKey: CryptoKey;
  private readonly sendDir: E2eeDirection;
  private readonly recvDir: E2eeDirection;
  private outboundCounter = 0n;
  private inboundCounter = 0n;

  private constructor(
    sessionId: Uint8Array,
    transcriptHashB64: string,
    sendKey: CryptoKey,
    recvKey: CryptoKey,
    role: 'client' | 'host',
  ) {
    this.sessionId = sessionId;
    this.transcriptHashB64 = transcriptHashB64;
    this.sendKey = sendKey;
    this.recvKey = recvKey;
    this.sendDir = role === 'client' ? 0 : 1;
    this.recvDir = role === 'client' ? 1 : 0;
  }

  static async derive(params: {
    role: 'client' | 'host';
    myEphemeral: E2eeKeyPair;
    peerEphemeralPubB64: string;
    hostStaticKey?: E2eeKeyPair;
    pinnedHostPubB64: string;
    clientNonceB64: string;
    hostNonceB64: string;
    transport: 'direct' | 'relay';
    relaySpaceId?: string;
    latchStore?: E2eeHostLatchStore;
  }): Promise<E2eeV2Session> {
    if (params.latchStore) {
      assertNoE2eeDowngrade(params.latchStore, params.pinnedHostPubB64, E2EE_PROTOCOL_VERSION);
    }
    const peerEphRaw = fromBase64Url(params.peerEphemeralPubB64);
    const hostStaticRaw = fromBase64Url(params.pinnedHostPubB64);
    const dhEE = await deriveSharedBits(params.myEphemeral.privateKey, peerEphRaw);
    const dhES =
      params.role === 'client'
        ? await deriveSharedBits(params.myEphemeral.privateKey, hostStaticRaw)
        : await deriveSharedBits(params.hostStaticKey!.privateKey, peerEphRaw);

    const ikm = new Uint8Array(dhEE.byteLength + dhES.byteLength);
    ikm.set(dhEE, 0);
    ikm.set(dhES, dhEE.byteLength);

    const clientEph = params.role === 'client' ? params.myEphemeral.publicKeyB64 : params.peerEphemeralPubB64;
    const hostEph = params.role === 'host' ? params.myEphemeral.publicKeyB64 : params.peerEphemeralPubB64;
    const transcript = buildTranscriptBytes([
      'remote-ai/e2ee/v2',
      params.transport,
      params.relaySpaceId || '',
      params.pinnedHostPubB64,
      clientEph,
      hostEph,
      params.clientNonceB64,
      params.hostNonceB64,
    ]);
    const transcriptHash = new Uint8Array(await crypto.subtle.digest('SHA-256', transcript as BufferSource));

    const hkdfKey = await crypto.subtle.importKey('raw', ikm as BufferSource, 'HKDF', false, ['deriveBits']);
    const material = new Uint8Array(
      await crypto.subtle.deriveBits(
        {
          name: 'HKDF',
          hash: 'SHA-256',
          salt: transcriptHash as BufferSource,
          info: new TextEncoder().encode('remote-ai-e2ee-v2-keys'),
        },
        hkdfKey,
        (32 + 32 + 32) * 8,
      ),
    );
    const c2hRaw = material.slice(0, 32);
    const h2cRaw = material.slice(32, 64);
    const sessionId = material.slice(64, 96);

    const c2hKey = await crypto.subtle.importKey('raw', c2hRaw as BufferSource, { name: 'AES-GCM' }, false, ['encrypt', 'decrypt']);
    const h2cKey = await crypto.subtle.importKey('raw', h2cRaw as BufferSource, { name: 'AES-GCM' }, false, ['encrypt', 'decrypt']);

    if (params.latchStore && params.latchStore.isHydrated()) {
      params.latchStore.latch(params.pinnedHostPubB64);
    }

    return new E2eeV2Session(
      sessionId,
      toBase64Url(transcriptHash),
      params.role === 'client' ? c2hKey : h2cKey,
      params.role === 'client' ? h2cKey : c2hKey,
      params.role,
    );
  }

  /** Verifies server ready envelope against the pinned host key before completing derivation. */
  static assertPinnedReady(ready: E2eeReadyV2, pinnedHostPubB64: string, expectedTransport: 'direct' | 'relay'): void {
    if (ready.v !== E2EE_PROTOCOL_VERSION || ready.t !== 'e2ee_ready') {
      throw new Error('Invalid E2EE ready envelope');
    }
    if (!equalBytes(fromBase64Url(ready.hostPubB64), fromBase64Url(pinnedHostPubB64))) {
      throw new Error('Host public key mismatch (possible MITM)');
    }
    if (ready.transport !== expectedTransport) {
      throw new Error('E2EE transport binding mismatch');
    }
  }

  async encryptFrame(plaintext: Uint8Array, payloadKind: E2eePayloadKind = 0): Promise<Uint8Array> {
    const counter = this.outboundCounter;
    this.outboundCounter += 1n;
    const aad = encodeE2eeLogicalHeader(this.sessionId, this.sendDir, payloadKind, counter);
    const iv = buildAesGcmIv(this.sessionId, this.sendDir, payloadKind, counter);
    const cipherBuf = await crypto.subtle.encrypt(
      { name: 'AES-GCM', iv: iv as BufferSource, additionalData: aad as BufferSource },
      this.sendKey,
      plaintext as BufferSource,
    );
    const cipher = new Uint8Array(cipherBuf);
    const out = new Uint8Array(E2EE_GCM_IV_BYTES + cipher.byteLength);
    out.set(iv, 0);
    out.set(cipher, E2EE_GCM_IV_BYTES);
    return out;
  }

  async decryptFrame(frame: Uint8Array, expectedPayloadKind: E2eePayloadKind = 0): Promise<Uint8Array> {
    if (frame.byteLength <= E2EE_GCM_IV_BYTES + 16) {
      throw new Error('Truncated E2EE frame');
    }
    const counter = this.inboundCounter;
    const expectedIv = buildAesGcmIv(this.sessionId, this.recvDir, expectedPayloadKind, counter);
    const givenIv = frame.slice(0, E2EE_GCM_IV_BYTES);
    if (!equalBytes(givenIv, expectedIv)) {
      throw new Error('E2EE counter/direction/type verification failed');
    }
    const aad = encodeE2eeLogicalHeader(this.sessionId, this.recvDir, expectedPayloadKind, counter);
    const plainBuf = await crypto.subtle.decrypt(
      { name: 'AES-GCM', iv: givenIv as BufferSource, additionalData: aad as BufferSource },
      this.recvKey,
      frame.slice(E2EE_GCM_IV_BYTES) as BufferSource,
    );
    this.inboundCounter += 1n;
    return new Uint8Array(plainBuf);
  }
}

export function encodeHeaderEnvelope(obj: Record<string, unknown>): string {
  return toBase64Url(new TextEncoder().encode(JSON.stringify(obj)));
}

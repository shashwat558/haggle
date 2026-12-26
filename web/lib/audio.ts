const WORKLET = `
class Capture extends AudioWorkletProcessor {
  constructor() {
    super();
    this.ratio = sampleRate / 8000;
    this.pos = 0;
    this.acc = 0;
    this.cnt = 0;
    this.frame = new Int16Array(160);
    this.n = 0;
    this.energy = 0;
  }
  process(inputs) {
    const ch = inputs[0] && inputs[0][0];
    if (!ch) return true;
    for (let i = 0; i < ch.length; i++) {
      this.acc += ch[i];
      this.cnt++;
      this.pos += 1;
      if (this.pos >= this.ratio) {
        this.pos -= this.ratio;
        const v = Math.max(-1, Math.min(1, this.acc / this.cnt));
        this.acc = 0;
        this.cnt = 0;
        const s = Math.round(v * 32767);
        this.frame[this.n++] = s;
        this.energy += s * s;
        if (this.n === 160) {
          this.port.postMessage({ pcm: this.frame.buffer.slice(0), rms: Math.sqrt(this.energy / 160) });
          this.n = 0;
          this.energy = 0;
        }
      }
    }
    return true;
  }
}
registerProcessor("haggle-capture", Capture);
`;

export type Mic = { stop: () => void };

export async function startMic(
  ctx: AudioContext,
  onFrame: (pcm: ArrayBuffer, rms: number) => void,
): Promise<Mic> {
  const stream = await navigator.mediaDevices.getUserMedia({
    audio: { echoCancellation: true, noiseSuppression: true, autoGainControl: true, channelCount: 1 },
  });
  const url = URL.createObjectURL(new Blob([WORKLET], { type: "application/javascript" }));
  await ctx.audioWorklet.addModule(url);
  URL.revokeObjectURL(url);
  const source = ctx.createMediaStreamSource(stream);
  const node = new AudioWorkletNode(ctx, "haggle-capture");
  const mute = ctx.createGain();
  mute.gain.value = 0;
  node.port.onmessage = (e: MessageEvent<{ pcm: ArrayBuffer; rms: number }>) =>
    onFrame(e.data.pcm, e.data.rms);
  source.connect(node);
  node.connect(mute);
  mute.connect(ctx.destination);
  return {
    stop() {
      node.port.onmessage = null;
      source.disconnect();
      node.disconnect();
      stream.getTracks().forEach((t) => t.stop());
    },
  };
}

export class Player {
  private next = 0;
  private sources = new Set<AudioBufferSourceNode>();
  private leftover: Uint8Array | null = null;
  level = 0;

  constructor(
    private ctx: AudioContext,
    private rate = 24000,
  ) {}

  push(data: ArrayBuffer) {
    let bytes = new Uint8Array(data);
    if (this.leftover) {
      const joined = new Uint8Array(this.leftover.length + bytes.length);
      joined.set(this.leftover);
      joined.set(bytes, this.leftover.length);
      bytes = joined;
      this.leftover = null;
    }
    if (bytes.length % 2) {
      this.leftover = bytes.slice(bytes.length - 1);
      bytes = bytes.slice(0, bytes.length - 1);
    }
    if (!bytes.length) return;
    const samples = new Int16Array(bytes.buffer, bytes.byteOffset, bytes.length / 2);
    const buffer = this.ctx.createBuffer(1, samples.length, this.rate);
    const out = buffer.getChannelData(0);
    let energy = 0;
    for (let i = 0; i < samples.length; i++) {
      out[i] = samples[i] / 32768;
      energy += out[i] * out[i];
    }
    this.level = Math.sqrt(energy / samples.length);
    const src = this.ctx.createBufferSource();
    src.buffer = buffer;
    src.connect(this.ctx.destination);
    const start = Math.max(this.next, this.ctx.currentTime + 0.06);
    src.start(start);
    this.next = start + buffer.duration;
    this.sources.add(src);
    src.onended = () => this.sources.delete(src);
  }

  get playing(): boolean {
    return this.ctx.currentTime < this.next;
  }

  clear() {
    for (const s of this.sources) {
      try {
        s.stop();
      } catch {}
    }
    this.sources.clear();
    this.next = 0;
  }
}

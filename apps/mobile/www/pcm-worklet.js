/**
 * Selia AudioWorkletProcessor (Task 03 — Maintained Native Audio Capture)
 * Downsamples live microphone Float32 frames to 16 kHz Int16 PCM with linear interpolation
 * and posts bounded 20ms (320-sample / 640-byte) chunks to the main thread.
 */
class SeliaPcm16Processor extends AudioWorkletProcessor {
  constructor() {
    super();
    this._targetRate = 16000;
    this._acc = [];
  }

  process(inputs) {
    const input = inputs && inputs[0] && inputs[0][0];
    if (!input || input.length === 0) {
      return true;
    }
    const ratio = sampleRate / this._targetRate;
    for (let pos = 0; pos < input.length; pos += ratio) {
      const idx = Math.floor(pos);
      const frac = pos - idx;
      const s0 = input[idx] || 0;
      const s1 = input[Math.min(idx + 1, input.length - 1)] || s0;
      const s = Math.max(-1, Math.min(1, s0 + (s1 - s0) * frac));
      this._acc.push(s < 0 ? (s * 32768) | 0 : (s * 32767) | 0);
      if (this._acc.length >= 320) {
        const chunk = new Int16Array(this._acc.splice(0, 320));
        this.port.postMessage(chunk.buffer, [chunk.buffer]);
      }
    }
    return true;
  }
}

registerProcessor('selia-pcm16-processor', SeliaPcm16Processor);

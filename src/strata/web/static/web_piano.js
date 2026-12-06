/* Lightweight WebAudio Concert Piano Synth for Local Studio Preview */
(function (global) {
  "use strict";

  class WebPianoSynth {
    constructor() {
      this.ctx = null;
      this.master = null;
    }

    ensureStarted() {
      if (!this.ctx) {
        const AudioCtx = global.AudioContext || global.webkitAudioContext;
        if (!AudioCtx) return false;
        this.ctx = new AudioCtx();
        this.master = this.ctx.createGain();
        this.master.gain.value = 0.32;
        this.master.connect(this.ctx.destination);
      }
      if (this.ctx.state === "suspended") {
        this.ctx.resume().catch(() => {});
      }
      return true;
    }

    playNote(pitch, velocity, durationS, delayS, unaCordaVal, isHuman) {
      if (!this.ensureStarted() || !this.ctx || !this.master) return;
      const now = this.ctx.currentTime + Math.max(0, delayS || 0);
      const freq = 440 * Math.pow(2, (pitch - 69) / 12);
      const velNorm = Math.max(0.1, Math.min(1.0, (velocity || 70) / 127));
      const unaNorm = Math.max(0, Math.min(1, (unaCordaVal || 0) / 127));
      const dur = Math.max(0.18, Math.min(2.6, durationS || 0.55));

      const osc1 = this.ctx.createOscillator();
      const osc2 = this.ctx.createOscillator();
      const filter = this.ctx.createBiquadFilter();
      const gain = this.ctx.createGain();

      osc1.type = "triangle";
      osc1.frequency.setValueAtTime(freq, now);
      osc2.type = "sine";
      osc2.frequency.setValueAtTime(freq * 2, now);

      filter.type = "lowpass";
      const cutoff = Math.min(7200, freq * (2.4 + 4.5 * velNorm * (1 - 0.55 * unaNorm)));
      filter.frequency.setValueAtTime(cutoff, now);

      const amp = (isHuman ? 0.24 : 0.16) * velNorm * (1 - 0.2 * unaNorm);
      gain.gain.setValueAtTime(0.0001, now);
      gain.gain.linearRampToValueAtTime(amp, now + 0.012 + 0.006 * unaNorm);
      gain.gain.exponentialRampToValueAtTime(0.0005, now + dur);

      osc1.connect(filter);
      osc2.connect(filter);
      filter.connect(gain);
      gain.connect(this.master);

      osc1.start(now);
      osc2.start(now);
      osc1.stop(now + dur + 0.04);
      osc2.stop(now + dur + 0.04);
    }

    stopAll() {
      if (this.master && this.ctx) {
        this.master.gain.setTargetAtTime(0.0001, this.ctx.currentTime, 0.015);
        setTimeout(() => {
          if (this.master && this.ctx) {
            this.master.gain.setValueAtTime(0.32, this.ctx.currentTime);
          }
        }, 80);
      }
    }
  }

  global.StrataWebPiano = new WebPianoSynth();
})(window);

/* Browser Web Audio Concert Piano Monitor with CC#64 Damper Sustain & CC#67 Una Corda Low-Pass */
(function (global) {
  "use strict";

  class WebPianoMonitor {
    constructor() {
      this.enabled = true;
      this.ctx = null;
      this.masterGain = null;
      this.unaFilter = null;
      this.activeVoices = new Map();
      this.damperCC64 = 48;
      this.unaCordaCC67 = 0;
    }

    ensureContext() {
      if (!this.enabled) return null;
      const AudioCtx = global.AudioContext || global.webkitAudioContext;
      if (!AudioCtx) return null;
      if (!this.ctx) {
        this.ctx = new AudioCtx();
        this.unaFilter = this.ctx.createBiquadFilter();
        this.unaFilter.type = "lowpass";
        this.unaFilter.frequency.value = 11000;
        this.unaFilter.Q.value = 0.7;

        this.masterGain = this.ctx.createGain();
        this.masterGain.gain.value = 0.55;

        this.unaFilter.connect(this.masterGain);
        this.masterGain.connect(this.ctx.destination);
      }
      if (this.ctx.state === "suspended") {
        this.ctx.resume().catch(() => {});
      }
      return this.ctx;
    }

    setPedals(damperCC64, unaCordaCC67) {
      this.damperCC64 = Number(damperCC64 || 0);
      this.unaCordaCC67 = Number(unaCordaCC67 || 0);
      if (this.unaFilter && this.ctx) {
        const normUna = Math.max(0, Math.min(1, this.unaCordaCC67 / 127));
        const cutoff = 11000 - normUna * 8800; // 11kHz down to 2.2kHz under Una Corda
        this.unaFilter.frequency.setTargetAtTime(cutoff, this.ctx.currentTime, 0.03);
      }
    }

    noteOn(pitch, velocity, isHuman) {
      const ctx = this.ensureContext();
      if (!ctx || !this.unaFilter) return;

      const p = Number(pitch);
      this.noteOff(p, true);

      const now = ctx.currentTime;
      const freq = 440 * Math.pow(2, (p - 69) / 12);
      const velNorm = Math.max(0.08, Math.min(1, Number(velocity || 64) / 127));
      const unaNorm = Math.max(0, Math.min(1, this.unaCordaCC67 / 127));

      const voiceGain = ctx.createGain();
      const peakAmp = 0.17 * velNorm * (1 - 0.24 * unaNorm) * (isHuman ? 1.15 : 0.88);
      const attack = 0.006 + 0.008 * unaNorm;
      voiceGain.gain.setValueAtTime(0.0001, now);
      voiceGain.gain.linearRampToValueAtTime(peakAmp, now + attack);
      voiceGain.gain.exponentialRampToValueAtTime(Math.max(0.002, peakAmp * 0.35), now + 0.9);

      const osc1 = ctx.createOscillator();
      osc1.type = "triangle";
      osc1.frequency.setValueAtTime(freq, now);

      const osc2 = ctx.createOscillator();
      osc2.type = "sine";
      osc2.frequency.setValueAtTime(freq * 2.001, now);

      const g2 = ctx.createGain();
      g2.gain.setValueAtTime(0.28 * velNorm * (1 - 0.55 * unaNorm), now);

      osc1.connect(voiceGain);
      osc2.connect(g2);
      g2.connect(voiceGain);
      voiceGain.connect(this.unaFilter);

      osc1.start(now);
      osc2.start(now);
      this.activeVoices.set(p, { osc1, osc2, voiceGain });
    }

    noteOff(pitch, immediate) {
      const p = Number(pitch);
      const voice = this.activeVoices.get(p);
      if (!voice || !this.ctx) return;
      this.activeVoices.delete(p);

      const now = this.ctx.currentTime;
      const damperNorm = Math.max(0, Math.min(1, this.damperCC64 / 127));
      const releaseTau = immediate ? 0.03 : (0.14 + damperNorm * 1.1);
      try {
        voice.voiceGain.gain.cancelScheduledValues(now);
        voice.voiceGain.gain.setValueAtTime(Math.max(0.0001, voice.voiceGain.gain.value), now);
        voice.voiceGain.gain.exponentialRampToValueAtTime(0.0001, now + releaseTau);
        voice.osc1.stop(now + releaseTau + 0.04);
        voice.osc2.stop(now + releaseTau + 0.04);
      } catch (_e) {}
    }

    panic() {
      for (const pitch of Array.from(this.activeVoices.keys())) {
        this.noteOff(pitch, true);
      }
    }
  }

  global.WebPianoMonitor = WebPianoMonitor;
})(window);

(() => {
  "use strict";

  const LIVE_MODE = Boolean(window.DISKLAVIER_LIVE_MODE);

  const STYLE_LABELS = {
    broken_chord_barcarolle: "分散和音・バルカローレ",
    cantabile_polyphony: "カンタービレ多声対位",
    impressionist_pedal: "印象派・半ペダル共鳴",
    dramatic_octave_chorale: "重厚コラール・オクターヴ",
    minimalist_pulse: "静謐反復アルペジオ",
    countermelody_tenor: "内声テノール対旋律",
    open_arpeggio_10th: "開離アルペジオ",
    chorale_voicing: "コラール四声和音",
    alberti_lyrical: "叙情アルベルティ伴奏",
  };

  const MODE_LABELS = {
    parallel: "単旋律・同時並走",
    piano: "鍵盤衝突ガード・再解釈",
    notagen: "NotaGen / LLM 自動展開",
    library: "デモ試聴・Solo比較",
  };

  const NOTE_NAMES = ["C", "C#", "D", "D#", "E", "F", "F#", "G", "G#", "A", "A#", "B"];

  const PC_KEY_TO_MIDI = {
    KeyA: 60,
    KeyW: 61,
    KeyS: 62,
    KeyE: 63,
    KeyD: 64,
    KeyF: 65,
    KeyT: 66,
    KeyG: 67,
    KeyY: 68,
    KeyH: 69,
    KeyU: 70,
    KeyJ: 71,
    KeyK: 72,
  };

  function midiToName(midi) {
    const m = Math.max(21, Math.min(108, Math.round(Number(midi) || 60)));
    return `${NOTE_NAMES[m % 12]}${Math.floor(m / 12) - 1}`;
  }

  function midiToFreq(midi) {
    return 440 * Math.pow(2, (midi - 69) / 12);
  }

  function clamp(v, lo, hi) {
    return Math.max(lo, Math.min(hi, v));
  }

  function formatTime(sec) {
    const s = Math.max(0, Number(sec) || 0);
    const mins = Math.floor(s / 60);
    const rem = s - mins * 60;
    return `${mins}:${rem.toFixed(1).padStart(4, "0")}`;
  }

  function normNote(raw) {
    if (!raw || typeof raw !== "object") return null;
    const p = Number(raw.pitch ?? raw.p ?? 60);
    const t = Number(raw.onset_s ?? raw.t ?? 0);
    const d = Math.max(0.08, Number(raw.duration_s ?? raw.d ?? 0.45));
    const v = clamp(Number(raw.velocity ?? raw.v ?? 64), 1, 127);
    const h = String(raw.hand ?? raw.h ?? (p >= 60 ? "rh" : "lh"));
    const r = String(raw.role ?? raw.r ?? "");
    return { p, t, d, v, h, r };
  }

  // ===========================================================================
  // WebAudio Polyphonic Acoustic Piano & Cello Synthesizer (with Hall Reverb)
  // ===========================================================================
  class HallWebAudioEngine {
    constructor() {
      this.ctx = null;
      this.masterGain = null;
      this.dryGain = null;
      this.wetGain = null;
      this.convolver = null;
      this.activeVoices = new Set();
      this.muted = false;
      this.lastLevelDb = -60;
    }

    ensure() {
      if (this.ctx) {
        if (this.ctx.state === "suspended") {
          this.ctx.resume().catch(() => {});
        }
        return this.ctx;
      }
      const AC = window.AudioContext || window.webkitAudioContext;
      if (!AC) return null;
      const ctx = new AC();
      const master = ctx.createGain();
      master.gain.value = this.muted ? 0 : 0.72;

      const compressor = ctx.createDynamicsCompressor();
      compressor.threshold.value = -14;
      compressor.ratio.value = 3.2;

      const dry = ctx.createGain();
      dry.gain.value = 0.84;

      const wet = ctx.createGain();
      wet.gain.value = 0.24;

      const convolver = ctx.createConvolver();
      convolver.buffer = this._makeHallImpulse(ctx, 1.9, 2.6);

      dry.connect(compressor);
      wet.connect(convolver);
      convolver.connect(compressor);
      compressor.connect(master);
      master.connect(ctx.destination);

      this.ctx = ctx;
      this.masterGain = master;
      this.dryGain = dry;
      this.wetGain = wet;
      this.convolver = convolver;
      return ctx;
    }

    _makeHallImpulse(ctx, seconds, decay) {
      const len = Math.floor(ctx.sampleRate * seconds);
      const buf = ctx.createBuffer(2, len, ctx.sampleRate);
      for (let ch = 0; ch < 2; ch++) {
        const data = buf.getChannelData(ch);
        for (let i = 0; i < len; i++) {
          const env = Math.pow(1 - i / len, decay);
          data[i] = (Math.random() * 2 - 1) * env * 0.45;
        }
      }
      return buf;
    }

    setMuted(flag) {
      this.muted = Boolean(flag);
      if (this.masterGain && this.ctx) {
        this.masterGain.gain.setTargetAtTime(this.muted ? 0 : 0.72, this.ctx.currentTime, 0.02);
      }
    }

    playNote(midi, velocity = 64, durationS = 0.65, options = {}) {
      if (this.muted) return;
      const ctx = this.ensure();
      if (!ctx) return;

      const when = ctx.currentTime + Math.max(0, options.delayS || 0);
      const isHuman = Boolean(options.human);
      const unaCorda = Number(options.cc67 || 0) >= 40;
      const damperBoost = Number(options.cc64 || 0) >= 48 ? 0.55 : 0.08;
      const freq = midiToFreq(midi);
      const amp = clamp((velocity / 127) * (isHuman ? 0.22 : 0.16), 0.015, 0.24);
      const dur = clamp(durationS + damperBoost, 0.12, 3.6);

      const env = ctx.createGain();
      env.gain.setValueAtTime(0.0001, when);
      env.gain.linearRampToValueAtTime(amp, when + (isHuman ? 0.028 : 0.008));
      env.gain.exponentialRampToValueAtTime(Math.max(0.0008, amp * 0.38), when + Math.min(dur * 0.45, 0.55));
      env.gain.exponentialRampToValueAtTime(0.0001, when + dur);

      const filter = ctx.createBiquadFilter();
      filter.type = "lowpass";
      const cutoff = unaCorda ? Math.min(3400, freq * 3.1) : Math.min(7200, freq * 5.8 + velocity * 18);
      filter.frequency.setValueAtTime(cutoff, when);
      filter.frequency.exponentialRampToValueAtTime(Math.max(320, cutoff * 0.42), when + dur);

      const osc1 = ctx.createOscillator();
      osc1.type = isHuman ? "sawtooth" : "triangle";
      osc1.frequency.setValueAtTime(freq, when);

      const osc2 = ctx.createOscillator();
      osc2.type = "sine";
      osc2.frequency.setValueAtTime(freq * 2, when);

      const g2 = ctx.createGain();
      g2.gain.value = unaCorda ? 0.12 : 0.28;

      osc1.connect(filter);
      osc2.connect(g2);
      g2.connect(filter);
      filter.connect(env);
      env.connect(this.dryGain);
      env.connect(this.wetGain);

      const handle = { osc1, osc2, env };
      this.activeVoices.add(handle);
      this.lastLevelDb = Math.max(this.lastLevelDb, -36 + (velocity / 127) * 28);

      osc1.start(when);
      osc2.start(when);
      osc1.stop(when + dur + 0.04);
      osc2.stop(when + dur + 0.04);
      osc1.onended = () => {
        this.activeVoices.delete(handle);
        try {
          env.disconnect();
        } catch (_) {}
      };
    }

    stopAll() {
      if (!this.ctx) return;
      const now = this.ctx.currentTime;
      for (const v of this.activeVoices) {
        try {
          v.env.gain.cancelScheduledValues(now);
          v.env.gain.setTargetAtTime(0.0001, now, 0.015);
          v.osc1.stop(now + 0.06);
          v.osc2.stop(now + 0.06);
        } catch (_) {}
      }
      this.activeVoices.clear();
    }
  }

  const audio = new HallWebAudioEngine();

  // ===========================================================================
  // State
  // ===========================================================================
  const state = {
    activeView: LIVE_MODE ? "parallel" : "library",
    connProduction: false,
    monitorAudio: true,
    soloHumanOnly: false,
    diagVisible: true,
    projectionClean: false,
    stage: null,
    ws: null,
    wsConnected: false,
    inspectedCand: {
      parallel: null,
      piano: null,
    },
    userPinnedCand: {
      parallel: null,
      piano: null,
    },
    hasLiveSync: false,
    lastRenderedTurnId: -1,
    lastTurnRevision: -1,
    auditionTimer: null,
    browserHumanKeys: new Map(), // pitch -> expiryTs
    notagen: {
      status: "idle",
      active_backend: "auto",
      bars_completed: 0,
      target_bars: 8,
      ttft_ms: 0,
      abc_text: "",
      notes: [],
      commentary_ja: "",
      guard_summary: "待機中",
      pedal_cc64: 0,
      pedal_cc67: 0,
      key_sig: "Dm",
      playedBars: 0,
      simTimer: null,
    },
    // Mode 4 Library State
    catalog: null,
    filteredPieces: [],
    activeFilter: "all",
    activeStyle: "all",
    searchText: "",
    selectedPieceMeta: null,
    pieceData: null,
    libPlaying: false,
    libStartPerfMs: 0,
    libCursorSec: 0,
    libTriggeredIdx: 0,
    libRafId: null,
    layers: {
      human: { mute: false, solo: false },
      melody: { mute: false, solo: false },
      harmony: { mute: false, solo: false },
      bass: { mute: false, solo: false },
    },
  };

  let pieceAbortCtrl = null;
  let lastFocusedBeforeHelp = null;

  // Offline / Static Demo Fallback Snapshot for Piano-Only Simultaneous Layering
  function createDefaultOfflineStage(mode = "piano") {
    return {
      mode,
      production_mode: false,
      demo_enabled: false,
      monitor_audio: true,
      live_listening: true,
      solo_human_only: false,
      human_active_pitches: [],
      active_preset: "単旋律 同時並行レイヤリング",
      turn_id: 1,
      turn_revision: -1,
      hybrid: {
        mode: "MAC_LOCAL_ONLY",
        active_backend: LIVE_MODE ? "mac_local" : "webaudio_demo",
        last_rtt_ms: 0.0,
        failover_active: false,
        failover_count: 0,
      },
      field_recorder: {
        active: false,
        session_id: "",
        midi_in_count: 0,
        midi_out_count: 0,
        trace_count: 0,
      },
      parallel_engine: {
        phase: "layering",
        bpm: 76.0,
        rubato_ratio: 1.0,
        fast_latency_ms: 1.2,
        collisions_avoided: 2,
        semitone_clashes_slid: 1,
        echo_suppressed_count: 0,
        occupied_zone_pitches: [60, 61, 62, 63, 64],
        harmonic_field: {
          repetition_index: 1,
          evolution_stage: "stage1_transparent_fifth",
          evolution_label_ja: "第1層: 透明な五度と低音支え",
          tonal_center: "D_minor",
          tonal_center_ja: "ニ短調",
          current_chord: "Dm9",
          chord_progression: ["Dm9", "Gm11", "BbM7", "A7sus4"],
          monologue_ja: "単旋律D4→F4→A4に対し、D2-A2の透明な五度バスと浅いハーフペダルを重ねて空間を開く。",
          layer_plan: {
            bass_anchor_density: 0.72,
            inner_harmony_density: 0.26,
            counterpoint_obligato_density: 0.05,
            upper_resonance_density: 0.10,
          },
          pedal_policy: {
            damper_cc64_depth: 54,
            una_corda_cc67_depth: 26,
          },
        },
      },
      telemetry_hud: {
        parallel_compose_ms: 1.2,
        llm_ttft_ms: 282.0,
        speculative_hits: 2,
        speculative_misses: 0,
        l5_jitter_ms: 1.1,
        active_workers: 6,
        total_workers: 6,
        active_voices: 4,
        hard_limit: 30,
        vram_used_gb: 3.1,
        vram_total_gb: 8.0,
      },
      perception: {
        f0_hz: 293.66,
        note_name: "D4",
        articulation: "Cantabile",
        vibrato_cents: 0,
        nlms_erle_db: 0.0,
        breath_gauge: 0.68,
        turn_ready: true,
        echo_suppressed_count: 0,
        pedal_cc64: 54,
        pedal_cc67: 26,
      },
      intent: {
        act_number: 1,
        tonal_center: "Dm",
        chord_progression: ["Dm9", "Gm11", "BbM7", "A7sus4"],
        monologue_ja:
          "単旋律D4→F4→A4に対し、D2-A2の透明な五度バスと浅いハーフペダルを重ねて空間を開く。",
      },
      output: {
        active_pitches: [38, 45, 65, 69],
        active_voices: 4,
        hard_limit: 30,
        pedal_cc64: 54,
        pedal_cc67: 26,
      },
      candidates: [
        {
          candidate_id: "A",
          label_ja: "案A — 透明な五度＋低音支え",
          total_score: 0.946,
          adopted: true,
          pitch_range_str: "D2–A4",
          beauty_summary: "採用: 指先±2半音回避・短2度衝突ゼロで透明五度を重ねる (94.6%)",
          rejection_tag_ja: "採用",
          events: [
            { pitch: 62, onset_s: 0.0, duration_s: 0.8, velocity: 70, hand: "human" },
            { pitch: 65, onset_s: 0.6, duration_s: 0.8, velocity: 74, hand: "human" },
            { pitch: 69, onset_s: 1.2, duration_s: 1.0, velocity: 78, hand: "human" },
            { pitch: 67, onset_s: 1.9, duration_s: 1.1, velocity: 72, hand: "human" },
            { pitch: 38, onset_s: 0.02, duration_s: 2.2, velocity: 54, hand: "lh" },
            { pitch: 45, onset_s: 0.04, duration_s: 1.9, velocity: 46, hand: "lh" },
            { pitch: 53, onset_s: 0.62, duration_s: 1.3, velocity: 48, hand: "lh" },
            { pitch: 74, onset_s: 1.24, duration_s: 1.2, velocity: 52, hand: "rh" },
            { pitch: 72, onset_s: 1.94, duration_s: 1.2, velocity: 50, hand: "rh" },
          ],
        },
        {
          candidate_id: "B",
          label_ja: "案B — 密集テノール内声",
          total_score: 0.748,
          adopted: false,
          pitch_range_str: "C4–E4",
          rejection_tag_ja: "棄却: 人間の指先±2半音占有ゾーンへ近接 (-19.8点)",
          events: [
            { pitch: 62, onset_s: 0.0, duration_s: 0.9, velocity: 62, hand: "human" },
            { pitch: 61, onset_s: 0.15, duration_s: 0.9, velocity: 50, hand: "lh" },
            { pitch: 64, onset_s: 0.45, duration_s: 0.9, velocity: 52, hand: "lh" },
          ],
        },
        {
          candidate_id: "C",
          label_ja: "案C — 高域アルペジオ",
          total_score: 0.712,
          adopted: false,
          pitch_range_str: "C5–G6",
          rejection_tag_ja: "棄却: 低音バスの支え不足により和声安定度低下 (-23.4点)",
          events: [
            { pitch: 72, onset_s: 0.0, duration_s: 0.6, velocity: 54, hand: "rh" },
            { pitch: 76, onset_s: 0.45, duration_s: 0.6, velocity: 56, hand: "rh" },
            { pitch: 79, onset_s: 0.9, duration_s: 0.7, velocity: 58, hand: "rh" },
          ],
        },
        {
          candidate_id: "D",
          label_ja: "案D — 順次音階進行",
          total_score: 0.562,
          adopted: false,
          pitch_range_str: "D4–A4",
          rejection_tag_ja: "棄却: 反復時の再解釈がなく単調 (-38.4点)",
          events: [
            { pitch: 62, onset_s: 0.0, duration_s: 0.4, velocity: 50, hand: "rh" },
            { pitch: 64, onset_s: 0.4, duration_s: 0.4, velocity: 50, hand: "rh" },
            { pitch: 65, onset_s: 0.8, duration_s: 0.4, velocity: 50, hand: "rh" },
            { pitch: 67, onset_s: 1.2, duration_s: 0.4, velocity: 50, hand: "rh" },
          ],
        },
      ],
      latest_logic_trace: {
        turn_id: 1,
        L1_PERCEPTION: {
          mode: "piano",
          note_name: "D4",
          midi_pitch: 62,
          f0_hz: 293.66,
          detected_chord: "Dm9",
          articulation: "Cantabile",
          vibrato_cents: 0.0,
          breath_gauge: 0.68,
          turn_ready: true,
          turn_reason: "同時並行レイヤリング稼働",
          nlms_erle_db: 0.0,
          echo_suppressed_count: 0,
          human_notes_pitches: ["D4", "F4", "A4", "G4"],
        },
        TOKEN_ECON: {
          raw_tokens_est: 420,
          compressed_tokens_est: 96,
          tokens_saved: 324,
          compression_ratio_pct: 77.1,
          compact_context_preview: "key=Dm | motif=[D4,F4,A4,G4] | rep=1 | guard=±2st | pedal=transparent_half",
        },
        L2_LOGIC_CHAIN: {
          act_number: 1,
          act_label_ja: "第1層: 透明な五度＋バス",
          phrase_function: "stage1_transparent_fifth",
          hypothesis_ja:
            "単旋律初回提示に対し、D2-A2の透明な五度バスと浅いハーフペダルを重ねて空間を開く。",
          interaction_stance: "counterpoint",
          tonal_center: "Dm",
          voicing_structure: "LH_open5th + RH_cantabile",
          pedal_strategy: "half_clear",
          damper_cc64_plan: [54, 64, 48],
          una_corda_cc67_plan: [26, 32],
          llm_source: "webaudio_demo",
        },
        L3_CANDIDATES: [
          {
            candidate_id: "A",
            label_ja: "案A — 透明な五度＋低音支え",
            adopted: true,
            total_score_pct: 94.6,
            scores: { consonance_pct: 97, polyphony_pct: 92, cantabile_pct: 94, pedal_sync_pct: 92 },
            rejection_reason_ja: "採用（指先保護±2半音・短2度衝突ゼロ通過）",
          },
          {
            candidate_id: "B",
            label_ja: "案B — 密集テノール内声",
            adopted: false,
            total_score_pct: 74.8,
            scores: { consonance_pct: 68, polyphony_pct: 80, cantabile_pct: 76, pedal_sync_pct: 75 },
            rejection_reason_ja: "棄却: 人間の指先±2半音占有ゾーンへ近接 (-19.8点)",
          },
          {
            candidate_id: "C",
            label_ja: "案C — 高域アルペジオ",
            adopted: false,
            total_score_pct: 71.2,
            scores: { consonance_pct: 79, polyphony_pct: 62, cantabile_pct: 72, pedal_sync_pct: 68 },
            rejection_reason_ja: "棄却: 低音バスの支え不足により安定度低下 (-23.4点)",
          },
          {
            candidate_id: "D",
            label_ja: "案D — 順次音階進行",
            adopted: false,
            total_score_pct: 56.2,
            scores: { consonance_pct: 72, polyphony_pct: 41, cantabile_pct: 58, pedal_sync_pct: 54 },
            rejection_reason_ja: "棄却: 単調な順次進行・再解釈不足 (-38.4点)",
          },
        ],
        REALIZER_DIFF: {
          raw_note_count: 8,
          realized_note_count: 9,
          monophonic_gaps_before_pct: 12.5,
          monophonic_gaps_after_pct: 0.0,
          mono_gaps_fixed_pct: 12.5,
          vertical_clashes_before: 1,
          vertical_clashes_after: 0,
          dissonances_resolved: 1,
          pedal_events_added: 3,
          summary_ja: "指先衝突回避 2件・短2度スライド解除 1件（和声監査クリア）",
        },
        TIMING_BUDGET: {
          perception_ms: 1.2,
          network_rtt_ms: 0.0,
          gpu_infer_ms: 28.4,
          lookahead_ms: 14.0,
          total_response_ms: 29.6,
          backend_source: LIVE_MODE ? "mac_local" : "webaudio_demo",
        },
      },
    };
  }

  state.stage = createDefaultOfflineStage("piano");

  // ===========================================================================
  // Helpers for API & Safe DOM access
  // ===========================================================================
  const $ = (id) => document.getElementById(id);
  const Eng = () => window.DisklavierScoreEngraver || {};
  const fmtChord = (s) => (Eng().formatChordSymbol ? Eng().formatChordSymbol(s) : String(s || "--"));
  const fmtNote = (s) => (Eng().formatNoteName ? Eng().formatNoteName(s) : String(s || "--"));
  const fmtMusic = (s) => (Eng().formatMusicText ? Eng().formatMusicText(s) : String(s || ""));
  const fmtTonal = (s) => (Eng().formatTonalityJa ? Eng().formatTonalityJa(s) : String(s || ""));
  const fmtFunc = (s) => (Eng().formatPhraseFunctionJa ? Eng().formatPhraseFunctionJa(s) : String(s || ""));
  const fmtEngine = (s) => (Eng().formatEngineJa ? Eng().formatEngineJa(s) : String(s || ""));
  const fmtArt = (s) => (Eng().formatArticulationJa ? Eng().formatArticulationJa(s) : String(s || ""));
  const fmtTurnReason = (s) => (Eng().formatTurnReasonJa ? Eng().formatTurnReasonJa(s) : String(s || ""));
  const fmtPedal = (s) => (Eng().formatPedalStrategyJa ? Eng().formatPedalStrategyJa(s) : String(s || ""));
  const fmtTexture = (s) => (Eng().formatTextureJa ? Eng().formatTextureJa(s) : STYLE_LABELS[s] || String(s || ""));
  const fmtCompact = (s) => (Eng().formatCompactContextJa ? Eng().formatCompactContextJa(s) : String(s || ""));

  async function postJson(url, body = {}) {
    if (!LIVE_MODE) return null;
    try {
      const res = await fetch(url, {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify(body),
      });
      if (!res.ok) return null;
      return await res.json();
    } catch (_) {
      return null;
    }
  }

  async function fetchJson(url, options = {}) {
    try {
      const res = await fetch(url, options);
      if (!res.ok) return null;
      return await res.json();
    } catch (_) {
      return null;
    }
  }

  function showExportToast(elId, data) {
    const el = $(elId);
    if (!el) return;
    if (!data || data.error) {
      el.textContent = data?.error ? `保存エラー: ${data.error}` : "保存が完了しました";
      el.hidden = false;
      return;
    }
    const assets = data.assets || data.files || data;
    const parts = [];
    const mp3 = assets.mp3_url || assets.mp3;
    const wav = assets.wav_url || assets.wav;
    const mid = assets.mid_url || assets.mid || assets.midi;
    const xml = assets.musicxml_url || assets.musicxml;
    if (mp3) parts.push(`<a href="${mp3}" target="_blank" rel="noopener">MP3</a>`);
    if (wav) parts.push(`<a href="${wav}" target="_blank" rel="noopener">WAV</a>`);
    if (mid) parts.push(`<a href="${mid}" target="_blank" rel="noopener">MIDI</a>`);
    if (xml) parts.push(`<a href="${xml}" target="_blank" rel="noopener">MusicXML</a>`);
    if (data.obsidian_note || assets.obsidian) parts.push(`<span>Obsidianノート保存済</span>`);
    el.innerHTML = `<strong>保存完了:</strong> ${parts.length ? parts.join(" · ") : "ファイル書き出し完了"} <button class="btn compact" type="button" id="${elId}-close">閉じる</button>`;
    el.hidden = false;
    const btn = $(`${elId}-close`);
    if (btn) btn.onclick = () => { el.hidden = true; };
  }

  // ===========================================================================
  // VexFlow 4.2.5 Bravura Engraving Delegate: Hero Grand Staff & Mode 4 Score
  // ===========================================================================
  function renderGrandStaff(container, rawNotes, opts = {}) {
    if (!container) return;
    if (window.DisklavierScoreEngraver && typeof window.DisklavierScoreEngraver.renderGrandStaff === "function") {
      window.DisklavierScoreEngraver.renderGrandStaff(container, rawNotes, {
        ...opts,
        projectionClean: state.projectionClean,
      });
      return;
    }
    container.textContent = opts.emptyText || "楽譜彫刻モジュールを読み込んでいます...";
  }

  // ===========================================================================
  // Interactive Dual-Color Piano Keyboard Canvas (Mode 2: C3 48 .. C6 84)
  // ===========================================================================
  const PIANO_MIN = 48;
  const PIANO_MAX = 84;
  let pianoKeyHitboxes = [];

  function isBlackMidi(midi) {
    return [1, 3, 6, 8, 10].includes(((midi % 12) + 12) % 12);
  }

  function renderPianoKeyboard() {
    const canvas = $("canvas-piano-keys");
    if (!canvas) return;
    const rect = canvas.getBoundingClientRect();
    if (rect.width < 40 || rect.height < 40) return;

    const dpr = Math.min(window.devicePixelRatio || 1, 2);
    const w = Math.floor(rect.width * dpr);
    const h = Math.floor(rect.height * dpr);
    if (canvas.width !== w || canvas.height !== h) {
      canvas.width = w;
      canvas.height = h;
    }

    const ctx = canvas.getContext("2d");
    ctx.setTransform(dpr, 0, 0, dpr, 0, 0);
    const width = rect.width;
    const height = rect.height;

    ctx.fillStyle = state.projectionClean ? "#141517" : "#1C1D20";
    ctx.fillRect(0, 0, width, height);

    const now = performance.now();
    const humanSet = new Set(state.stage?.human_active_pitches || []);
    for (const [p, exp] of state.browserHumanKeys.entries()) {
      if (exp > now) humanSet.add(p);
      else state.browserHumanKeys.delete(p);
    }
    const occupiedSet = new Set(state.stage?.parallel_engine?.occupied_zone_pitches || []);
    humanSet.forEach((hp) => {
      for (let d = -2; d <= 2; d += 1) {
        if (hp + d >= PIANO_MIN && hp + d <= PIANO_MAX) occupiedSet.add(hp + d);
      }
    });
    const outputSet = new Set(state.stage?.output?.active_pitches || []);

    const candList = state.stage?.candidates || [];
    const adoptedCand = candList.find((c) => c.adopted) || candList[0];
    const aiPreviewSet = new Set(
      (adoptedCand?.events || [])
        .map(normNote)
        .filter((n) => n && n.h !== "human" && !occupiedSet.has(n.p))
        .slice(0, 8)
        .map((n) => n.p)
    );

    const whiteNotes = [];
    for (let m = PIANO_MIN; m <= PIANO_MAX; m++) {
      if (!isBlackMidi(m)) whiteNotes.push(m);
    }

    const whiteW = width / whiteNotes.length;
    const blackW = whiteW * 0.62;
    const blackH = height * 0.60;

    pianoKeyHitboxes = [];

    // Draw White Keys
    whiteNotes.forEach((m, idx) => {
      const x = idx * whiteW;
      let fill = "#EAE6DF";
      if (humanSet.has(m)) fill = "#A8C8E8";
      else if (occupiedSet.has(m)) fill = "#6C849A";
      else if (outputSet.has(m)) fill = "#C83E2B";
      else if (aiPreviewSet.has(m)) fill = "#E5C88F";

      ctx.fillStyle = fill;
      ctx.fillRect(x + 1, 2, whiteW - 2, height - 4);
      ctx.strokeStyle = "#161513";
      ctx.lineWidth = 1;
      ctx.strokeRect(x + 1, 2, whiteW - 2, height - 4);

      if (m % 12 === 0 || m === PIANO_MIN) {
        ctx.fillStyle = fill === "#C83E2B" ? "#EAE6DF" : "#1D1B18";
        ctx.font = '600 13px "Cascadia Mono", monospace';
        ctx.fillText(midiToName(m), x + 5, height - 10);
      }

      pianoKeyHitboxes.push({ midi: m, black: false, x, y: 0, w: whiteW, h: height });
    });

    // Draw Black Keys on top
    for (let m = PIANO_MIN; m <= PIANO_MAX; m++) {
      if (!isBlackMidi(m)) continue;
      const whiteIdxBefore = whiteNotes.filter((wm) => wm < m).length;
      const x = whiteIdxBefore * whiteW - blackW * 0.5;
      let fill = "#141317";
      if (humanSet.has(m)) fill = "#A8C8E8";
      else if (occupiedSet.has(m)) fill = "#3B5670";
      else if (outputSet.has(m)) fill = "#C83E2B";
      else if (aiPreviewSet.has(m)) fill = "#D4AF6A";

      ctx.fillStyle = fill;
      ctx.fillRect(x, 2, blackW, blackH);
      ctx.strokeStyle = "#3E3A32";
      ctx.lineWidth = 1;
      ctx.strokeRect(x, 2, blackW, blackH);

      pianoKeyHitboxes.unshift({ midi: m, black: true, x, y: 2, w: blackW, h: blackH });
    }
  }

  // ===========================================================================
  // Render Live State into Modes [1], [2], [3], and Diagnostic HUD
  // ===========================================================================
  function setPedalVisual(prefix, cc67, cc64) {
    const v67 = clamp(Math.round(cc67 || 0), 0, 127);
    const v64 = clamp(Math.round(cc64 || 0), 0, 127);
    const el67V = $(`${prefix}-p67-val`);
    const el67F = $(`${prefix}-p67-fill`);
    const el64V = $(`${prefix}-p64-val`);
    const el64F = $(`${prefix}-p64-fill`);
    if (el67V) el67V.textContent = String(v67);
    if (el67F) el67F.style.width = `${(v67 / 127) * 100}%`;
    if (el64V) el64V.textContent = String(v64);
    if (el64F) el64F.style.width = `${(v64 / 127) * 100}%`;
  }

  function updateActPills(containerId, actNum) {
    const box = $(containerId);
    if (!box) return;
    box.querySelectorAll(".act-pill").forEach((pill) => {
      const a = Number(pill.dataset.act || 1);
      pill.classList.toggle("active", a === actNum);
    });
  }

  function formatCandReason(cand) {
    if (!cand) return "比較待機中";
    if (cand.adopted) {
      const bs = cand.beauty_summary;
      if (bs && typeof bs === "object") {
        if (bs.summary_ja) return fmtMusic(bs.summary_ja);
        const cons = Math.round(Number(bs.consonance_score ?? 0));
        const poly = Number(bs.avg_polyphony ?? 0).toFixed(1);
        const mono = Number(bs.mono_ratio_pct ?? 0).toFixed(1);
        return `採用: 協和 ${cons}% / 平均${poly}声 / 単音${mono}%`;
      }
      return fmtMusic(bs || "採用（全監査項目通過・両手声部確定）");
    }
    return fmtMusic(cand.rejection_tag_ja || cand.rejection_detail || "監査基準未達により棄却");
  }

  function renderCandidateCards(modeKey, containerId, staffCanvasId, labelId) {
    const container = $(containerId);
    if (!container || !state.stage) return;
    const candidates = state.stage.candidates || [];
    const adopted = candidates.find((c) => c.adopted) || candidates[0];
    const pinnedId = state.userPinnedCand[modeKey];
    let selectedId = pinnedId && candidates.some((c) => c.candidate_id === pinnedId)
      ? pinnedId
      : (adopted ? adopted.candidate_id : "A");
    state.inspectedCand[modeKey] = selectedId;

    // Rule 4: Update fixed candidate DOM slots in place (never destroy/recreate cards)
    const slots = Array.from(container.querySelectorAll(".cand-pick-card"));
    const slotIds = ["A", "B", "C", "D"];
    slotIds.forEach((slotCid, idx) => {
      const card = slots[idx];
      if (!card) return;
      const cand = candidates.find((c) => String(c.candidate_id) === slotCid) || candidates[idx];
      const cid = cand ? String(cand.candidate_id || slotCid) : slotCid;
      const isAdopted = Boolean(cand?.adopted);
      const isInspecting = cid === selectedId;
      const pct = cand && cand.total_score != null ? (cand.total_score <= 1.0 ? cand.total_score * 100 : cand.total_score).toFixed(1) : "--";
      const reasonText = formatCandReason(cand);

      card.classList.toggle("adopted", isAdopted);
      card.classList.toggle("rejected", !isAdopted);
      card.classList.toggle("inspecting", isInspecting);
      card.setAttribute("data-candidate-id", cid);

      const idEl = card.querySelector(".cand-pick-id");
      const scEl = card.querySelector(".cand-pick-score");
      const rngEl = card.querySelector(".cand-range");
      const rsnEl = card.querySelector(".cand-pick-reason");
      if (idEl) idEl.textContent = `案${cid}${isAdopted ? " · 採用" : " · 棄却"}`;
      if (scEl) scEl.textContent = `${pct}%`;
      if (rngEl) rngEl.textContent = cand ? `${fmtMusic(cand.pitch_range_str || "--")} (${(cand.events || []).length}音)` : "--";
      if (rsnEl) rsnEl.textContent = reasonText;

      if (!card.dataset.slotBound) {
        card.dataset.slotBound = "1";
        card.addEventListener("click", () => {
          const clickedCid = card.getAttribute("data-candidate-id") || slotCid;
          state.userPinnedCand[modeKey] = clickedCid;
          state.inspectedCand[modeKey] = clickedCid;
          renderCandidateCards(modeKey, containerId, staffCanvasId, labelId);
        });
      }
    });

    const shown = candidates.find((c) => c.candidate_id === selectedId) || adopted;
    const lbl = $(labelId);
    if (lbl && shown) {
      if (state.soloHumanOnly && shown.adopted) {
        lbl.textContent = "表示中: 人間の単旋律のみ (Solo)";
      } else {
        lbl.textContent = shown.adopted
          ? `表示中: 案${shown.candidate_id}（採用候補）`
          : `表示中: 案${shown.candidate_id}（棄却案を比較確認中）`;
      }
    }
    const chords = (state.stage.intent?.chord_progression || []).map((c) => ({ chord: c }));
    const out = state.stage.output || {};
    const rawEvents = shown?.events || [];
    const displayEvents = state.soloHumanOnly && shown?.adopted
      ? rawEvents.filter((ev) => String(ev.hand || "") === "human" || String(ev.role || "").includes("human"))
      : rawEvents;
    renderGrandStaff($(staffCanvasId), displayEvents, {
      chords,
      tonality: state.stage.intent?.tonal_center || "D_minor",
      bpm: 72,
      cc64Curve: shown?.pedal_cc64_curve || out.pedal_cc64_curve || [],
      cc67Curve: shown?.pedal_cc67_curve || out.pedal_cc67_curve || [],
      pedalCc64: out.pedal_cc64,
      pedalCc67: out.pedal_cc67,
      rejected: Boolean(shown && !shown.adopted),
      rejectionReason: shown && !shown.adopted ? formatCandReason(shown) : "",
      problemNoteIndices: shown?.problem_note_indices || [],
      emptyText: "ターンを実行するとAIと人間の四声スコアがここに描画されます",
    });
  }

  function formatBackendLabel(backend, failoverActive = false) {
    const b = String(backend || "mac_local");
    if (b === "remote_rtx") return "自宅RTX 3070 (外部)";
    if (b === "mac_local_failover" || failoverActive) return "Macローカル退避中";
    if (b === "webaudio_demo") return "ブラウザWebAudio";
    return "Macローカル";
  }

  function renderLogicTrace(prefix, trace) {
    if (!trace || typeof trace !== "object") return;
    const l1 = trace.L1_PERCEPTION || {};
    const tok = trace.TOKEN_ECON || {};
    const l2 = trace.L2_LOGIC_CHAIN || {};
    const cands = Array.isArray(trace.L3_CANDIDATES) ? trace.L3_CANDIDATES : [];
    const rz = trace.REALIZER_DIFF || {};
    const tm = trace.TIMING_BUDGET || {};

    const setTxt = (id, val) => {
      const el = $(id);
      if (el && val != null) el.textContent = String(val);
    };

    setTxt(`${prefix}-tr-l1-meta`, `${fmtNote(l1.note_name || "--")} (${Number(l1.f0_hz || 0).toFixed(1)} Hz) · ${fmtChord(l1.detected_chord || "--")}`);
    const hNotes =
      Array.isArray(l1.human_notes_pitches) && l1.human_notes_pitches.length
        ? l1.human_notes_pitches.map((n) => fmtNote(n)).join("→")
        : "--";
    setTxt(
      `${prefix}-tr-l1-body`,
      `検出動機: ${hNotes} / 奏法: ${fmtArt(l1.articulation || "Cantabile")} (ヴィブラート ${Math.round(l1.vibrato_cents || 0)} ct) / 呼吸: ${Math.round(Number(l1.breath_gauge || 0) * 100)}% (${fmtTurnReason(l1.turn_reason || "--")})`
    );
    setTxt(
      `${prefix}-tr-l1-sub`,
      `自己打鍵遮断: ${l1.echo_suppressed_count || 0}音 / 指先±2半音衝突ガード稼働`
    );

    const rawTok = Number(tok.raw_tokens_est || 0);
    const compTok = Number(tok.compressed_tokens_est || 0);
    const ratioPct = Number(tok.compression_ratio_pct || 0).toFixed(1);
    setTxt(`${prefix}-tr-tok-meta`, `${rawTok} → ${compTok} tok`);
    setTxt(`${prefix}-tr-tok-body`, fmtCompact(tok.compact_context_preview) || "圧縮文脈なし");
    setTxt(`${prefix}-tr-tok-sub`, `節約トークン: ${tok.tokens_saved || Math.max(0, rawTok - compTok)} tok (${ratioPct}% 削減)`);

    setTxt(`${prefix}-tr-l2-meta`, `${l2.act_label_ja || `第${l2.act_number || 1}幕`} / ${fmtTonal(l2.tonal_center || "Dm")} (${fmtEngine(l2.llm_source || "rule")})`);
    setTxt(`${prefix}-tr-l2-body`, fmtMusic(l2.hypothesis_ja || l2.monologue_ja || "仮説生成待機中"));
    const cc64 = Array.isArray(l2.damper_cc64_plan) && l2.damper_cc64_plan.length ? l2.damper_cc64_plan.join("/") : "--";
    const cc67 = Array.isArray(l2.una_corda_cc67_plan) && l2.una_corda_cc67_plan.length ? l2.una_corda_cc67_plan.join("/") : "--";
    setTxt(`${prefix}-tr-l2-sub`, `方針: ${fmtPedal(l2.pedal_strategy || "--")} · 左ペダル(67)=[${cc67}] · 右ペダル(64)=[${cc64}]`);

    const adoptedCand = cands.find((c) => c.adopted) || cands[0];
    setTxt(
      `${prefix}-tr-l3-meta`,
      adoptedCand ? `採用: 案${adoptedCand.candidate_id} (${Number(adoptedCand.total_score_pct || 0).toFixed(1)}%)` : "4候補並列比較"
    );
    ["A", "B", "C", "D"].forEach((cid) => {
      const row = $(`${prefix}-tr-c-${cid}`);
      if (!row) return;
      const item = cands.find((c) => String(c.candidate_id || "").toUpperCase() === cid);
      if (!item) {
        row.classList.remove("adopted");
        row.textContent = `案${cid}: データなし`;
        return;
      }
      const sc = item.scores || {};
      row.classList.toggle("adopted", Boolean(item.adopted));
      row.textContent = `案${cid} (${Number(item.total_score_pct || 0).toFixed(1)}%) [協和${sc.consonance_pct ?? "--"} / 多声${sc.polyphony_pct ?? "--"} / 歌唱${sc.cantabile_pct ?? "--"} / ペダル${sc.pedal_sync_pct ?? "--"}] — ${fmtMusic(item.rejection_reason_ja || "")}`;
    });

    const fixedPct = Number(rz.mono_gaps_fixed_pct || 0).toFixed(1);
    setTxt(
      `${prefix}-tr-rz-meta`,
      `単音補正 ${fixedPct}% · 衝突解除 ${rz.dissonances_resolved || 0}件`
    );
    setTxt(`${prefix}-tr-rz-body`, fmtMusic(rz.summary_ja || "単音抜け・不協和音 0件"));
    setTxt(
      `${prefix}-tr-rz-sub`,
      `音符 ${rz.raw_note_count || 0}→${rz.realized_note_count || 0} / 単音率 ${Number(rz.monophonic_gaps_before_pct || 0).toFixed(1)}%→${Number(rz.monophonic_gaps_after_pct || 0).toFixed(1)}% / ペダル補完 +${rz.pedal_events_added || 0}点`
    );

    setTxt(`${prefix}-tr-tm-meta`, `合計 ${Number(tm.total_response_ms || 0).toFixed(1)} ms`);
    setTxt(
      `${prefix}-tr-tm-body`,
      `音響知覚 ${Number(tm.perception_ms || 0).toFixed(1)} ms / 通信RTT ${Number(tm.network_rtt_ms || 0).toFixed(1)} ms / 推論 ${Number(tm.gpu_infer_ms || 0).toFixed(1)} ms / 先読み ${Number(tm.lookahead_ms || 0).toFixed(1)} ms`
    );
    setTxt(`${prefix}-tr-tm-sub`, `実行バックエンド: ${formatBackendLabel(tm.backend_source)}`);
  }

  function renderDiagnosticHud() {
    const s = state.stage || {};
    const th = s.telemetry_hud || {};
    const out = s.output || {};
    const hyb = s.hybrid || {};

    const connEl = $("diag-conn-status");
    if (connEl) {
      if (!LIVE_MODE) connEl.textContent = "公開WebAudioデモ";
      else connEl.textContent = state.wsConnected ? "WS 60fps 稼働中" : "HTTP 同期";
    }
    const hybEl = $("diag-hybrid");
    if (hybEl) {
      hybEl.textContent = formatBackendLabel(hyb.active_backend, Boolean(hyb.failover_active));
    }
    const rttEl = $("diag-rtt");
    if (rttEl) {
      if (!LIVE_MODE) rttEl.textContent = "0 ms";
      else rttEl.textContent = `${Number(hyb.last_rtt_ms || 0).toFixed(1)} ms`;
    }
    const parEl = $("diag-parallel");
    if (parEl) {
      const pe = s.parallel_engine || {};
      const ms = pe.fast_latency_ms != null ? Number(pe.fast_latency_ms) : Number(th.parallel_compose_ms || 4.2);
      parEl.textContent = `${ms.toFixed(1)} ms`;
    }
    const llmEl = $("diag-llm");
    if (llmEl && th.llm_ttft_ms != null) {
      llmEl.textContent = `${Math.round(th.llm_ttft_ms)} ms`;
    }
    const specEl = $("diag-speculative");
    if (specEl) {
      const pe = s.parallel_engine || {};
      const col = Number(pe.collisions_avoided || 0);
      const cls = Number(pe.semitone_clashes_slid ?? pe.clashes_prevented ?? 0);
      specEl.textContent = `${col} / ${cls} 件`;
    }
    const jitEl = $("diag-jitter");
    if (jitEl && th.l5_jitter_ms != null) {
      jitEl.textContent = `${Number(th.l5_jitter_ms).toFixed(2)} ms`;
    }
    const wrkEl = $("diag-workers");
    if (wrkEl && th.active_workers != null) {
      wrkEl.textContent = `${th.active_workers} / ${th.total_workers || 6}`;
    }
    const vEl = $("diag-voices");
    if (vEl) {
      const voices = LIVE_MODE ? Number(out.active_voices ?? th.active_voices ?? 0) : audio.activeVoices.size;
      vEl.textContent = `${voices} / ${out.hard_limit || 30} 音`;
    }
    const vramEl = $("diag-vram");
    if (vramEl && th.vram_used_gb != null) {
      vramEl.textContent = `${Number(th.vram_used_gb).toFixed(1)} / ${Number(th.vram_total_gb || 8).toFixed(1)} GB`;
    }
  }

  function renderStageViews() {
    const s = state.stage;
    if (!s) return;

    const p = s.perception || {};
    const intent = s.intent || {};
    const out = s.output || {};
    const th = s.telemetry_hud || {};
    const pe = s.parallel_engine || {};
    const field = pe.harmonic_field || {};
    const lp = field.layer_plan || field.layers || {};
    const pp = field.pedal_policy || field.pedals || {};
    const chords = (field.chord_progression && field.chord_progression.length ? field.chord_progression : (field.chord_symbols && field.chord_symbols.length ? field.chord_symbols : intent.chord_progression)) || [];
    const primaryChord = field.current_chord || field.active_chord_symbol || chords[0] || intent.tonal_center || "Dm9";
    const stageStr = String(field.evolution_stage || "");
    const stageNum = stageStr.startsWith("stage4") ? 4 : (stageStr.startsWith("stage3") ? 3 : (stageStr.startsWith("stage2") ? 2 : 1));
    const actNum = Number(field.reharm_stage || (stageStr ? stageNum : 0) || intent.act_number || 1);
    const repNum = Number(field.repetition_index || pe.motif_repeat_count || actNum || 1);
    const turnId = Number(s.turn_id || 0);
    const turnRev = Number(s.turn_revision ?? turnId);
    if (state.lastRenderedTurnId < 0 || turnRev !== state.lastTurnRevision) {
      state.userPinnedCand.parallel = null;
      state.userPinnedCand.piano = null;
      const adoptedNew = (s.candidates || []).find((c) => c.adopted);
      if (adoptedNew) {
        state.inspectedCand.parallel = adoptedNew.candidate_id;
        state.inspectedCand.piano = adoptedNew.candidate_id;
      }
    }
    state.lastTurnRevision = turnRev;
    state.lastRenderedTurnId = turnId;
    if (s.solo_human_only != null) {
      state.soloHumanOnly = Boolean(s.solo_human_only);
    }

    const syncSoloButtons = () => {
      const solo = Boolean(state.soloHumanOnly);
      [$("btn-solo-toggle"), $("btn-lib-solo-toggle")].forEach((btn) => {
        if (!btn) return;
        btn.classList.toggle("vermilion", solo);
        btn.classList.toggle("active", !solo);
        btn.setAttribute("aria-pressed", solo ? "true" : "false");
        btn.textContent = solo ? "Solo比較: 人間単旋律のみ (AI消音中)" : "AI重音: ON (Solo比較切替)";
      });
    };
    syncSoloButtons();

    // Sync top connection button state in LIVE_MODE
    if (LIVE_MODE) {
      state.connProduction = Boolean(s.production_mode);
      const connBtn = $("btn-conn-mode");
      if (connBtn) {
        connBtn.classList.toggle("production", state.connProduction);
        connBtn.textContent = state.connProduction ? "接続: 実機本番 (Disklavier USB)" : "接続: デモ（仮想演奏）";
      }
      const demoBtn = $("btn-parallel-demo");
      if (demoBtn) {
        demoBtn.classList.toggle("vermilion", Boolean(s.demo_enabled));
        demoBtn.textContent = s.demo_enabled ? "単旋律デモ停止" : "単旋律で同時並走デモ開始";
      }
      const monBtn = $("btn-audio-monitor");
      if (monBtn) {
        state.monitorAudio = Boolean(s.monitor_audio);
        monBtn.classList.toggle("active", state.monitorAudio);
        monBtn.setAttribute("aria-pressed", state.monitorAudio ? "true" : "false");
        monBtn.textContent = `PC音声: ${state.monitorAudio ? "ON" : "OFF"}`;
      }
      const listenBtn = $("btn-piano-live-listen");
      if (listenBtn) {
        const ll = Boolean(s.live_listening);
        listenBtn.classList.toggle("primary-fill", ll);
        listenBtn.classList.toggle("active", ll);
        listenBtn.setAttribute("aria-pressed", ll ? "true" : "false");
        listenBtn.textContent = `同時並行レイヤリング: ${ll ? "ON" : "OFF"}`;
      }
      const hybSel = $("sel-hybrid-mode");
      if (hybSel && s.hybrid?.mode && document.activeElement !== hybSel) {
        hybSel.value = s.hybrid.mode;
      }
      const recBtn = $("btn-field-record");
      if (recBtn) {
        const recActive = Boolean(s.field_recorder?.active);
        recBtn.classList.toggle("vermilion", recActive);
        recBtn.setAttribute("aria-pressed", recActive ? "true" : "false");
        recBtn.textContent = recActive ? "セッション記録: ON (保存中)" : "セッション記録: OFF";
      }
    }

    // Mode [1] Parallel Simultaneous Layering View
    if (state.activeView === "parallel") {
      updateActPills("parallel-act-arc", actNum);
      if ($("parallel-chord-val")) $("parallel-chord-val").textContent = fmtChord(primaryChord);
      if ($("parallel-chord-roman")) {
        $("parallel-chord-roman").textContent = fmtFunc(field.evolution_label_ja || field.functional_harmony_ja || intent.phrase_function || "stage1_transparent_fifth");
      }
      if ($("parallel-key-tonal")) {
        $("parallel-key-tonal").textContent = `${fmtTonal(field.tonal_center || field.tonality || intent.tonal_center || "Dm")} / 反復 ${repNum}回目`;
      }
      if ($("parallel-monologue")) {
        const memo = field.monologue_ja || field.director_memo_ja || intent.monologue_ja;
        if (memo) $("parallel-monologue").textContent = fmtMusic(memo);
      }

      const setLayerBar = (key, val) => {
        const pct = clamp(Math.round(Number(val ?? 0) * 100), 0, 100);
        if ($(`layer-${key}-val`)) $(`layer-${key}-val`).textContent = `${pct}%`;
        if ($(`layer-${key}-fill`)) $(`layer-${key}-fill`).style.width = `${pct}%`;
      };
      setLayerBar("bass", lp.bass_anchor_density ?? lp.bass_anchor ?? 0.72);
      setLayerBar("inner", lp.inner_harmony_density ?? lp.inner_arpeggio ?? 0.35);
      setLayerBar("obligato", lp.counterpoint_obligato_density ?? lp.counterpoint_obligato ?? 0.12);
      setLayerBar("upper", lp.upper_resonance_density ?? lp.upper_harmonics ?? 0.15);

      if ($("parallel-latency-val")) {
        const ms = Number(pe.fast_latency_ms ?? th.parallel_compose_ms ?? 3.8);
        $("parallel-latency-val").textContent = `${ms.toFixed(1)} ms`;
      }
      if ($("parallel-rubato-val")) {
        const bpm = Number(pe.rubato_bpm ?? pe.bpm ?? 76.0);
        const ratio = Number(pe.rubato_ratio || 1.0);
        $("parallel-rubato-val").textContent = `${bpm.toFixed(1)} BPM (${ratio.toFixed(2)}x)`;
      }
      if ($("parallel-guard-val")) {
        const col = Number(pe.collisions_avoided || 0);
        const cls = Number(pe.semitone_clashes_slid ?? pe.clashes_prevented ?? 0);
        $("parallel-guard-val").textContent = `${col} / ${cls} 件`;
      }
      if ($("parallel-echo-val")) {
        const echo = Number(pe.echo_suppressed_count ?? p.echo_suppressed_count ?? 0);
        $("parallel-echo-val").textContent = `${echo} 音`;
      }
      setPedalVisual(
        "parallel",
        out.pedal_cc67 ?? pp.una_corda_cc67_depth ?? pp.cc67 ?? p.pedal_cc67,
        out.pedal_cc64 ?? pp.damper_cc64_depth ?? pp.cc64 ?? p.pedal_cc64
      );
      renderCandidateCards("parallel", "parallel-cand-cards", "canvas-parallel-hero-staff", "parallel-hero-cand-label");
      renderLogicTrace("parallel", s.latest_logic_trace);
    }

    // Mode [2] Key Collision Guard & Interactive Keyboard View
    if (state.activeView === "piano") {
      updateActPills("piano-act-arc", actNum);
      if ($("piano-chord-val")) $("piano-chord-val").textContent = fmtChord(primaryChord);
      if ($("piano-chord-roman")) $("piano-chord-roman").textContent = fmtFunc(field.evolution_label_ja || field.functional_harmony_ja || intent.phrase_function || "i");
      if ($("piano-key-tonal")) $("piano-key-tonal").textContent = `${fmtTonal(field.tonal_center || field.tonality || intent.tonal_center || "Dm")} / 反復 ${repNum}回目`;
      if ($("piano-monologue") && (field.monologue_ja || field.director_memo_ja || intent.monologue_ja)) {
        $("piano-monologue").textContent = fmtMusic(field.monologue_ja || field.director_memo_ja || intent.monologue_ja);
      }
      if ($("piano-echo-val")) $("piano-echo-val").textContent = `${pe.echo_suppressed_count ?? p.echo_suppressed_count ?? 0} 音`;
      if ($("piano-voices-val")) $("piano-voices-val").textContent = `${out.active_voices || 0} / ${out.hard_limit || 30} 音`;
      if ($("piano-spec-val")) {
        const col = Number(pe.collisions_avoided || 0);
        const cls = Number(pe.semitone_clashes_slid ?? pe.clashes_prevented ?? 0);
        $("piano-spec-val").textContent = `回避 ${col} / 短2度 ${cls}`;
      }
      const breathPct = clamp(Math.round(Number(p.breath_gauge || 0) * 100), 0, 100);
      if ($("piano-breath-val")) $("piano-breath-val").textContent = `${breathPct}%`;
      if ($("piano-breath-fill")) {
        $("piano-breath-fill").style.width = `${breathPct}%`;
        $("piano-breath-fill").classList.toggle("ready", Boolean(p.turn_ready));
      }
      setPedalVisual("piano", out.pedal_cc67 ?? p.pedal_cc67, out.pedal_cc64 ?? p.pedal_cc64);
      renderPianoKeyboard();
      renderCandidateCards("piano", "piano-cand-cards", "canvas-piano-hero-staff", "piano-hero-cand-label");
      renderLogicTrace("piano", s.latest_logic_trace);
    }

    // Mode [3] NotaGen Live View
    if (state.activeView === "notagen") {
      const ng = s.notagen || state.notagen;
      renderNotaGenView(ng);
    }

    renderDiagnosticHud();
  }

  function renderNotaGenView(ng) {
    if (!ng) return;
    const statusMap = {
      idle: "待機中",
      streaming: "リアルタイム生成・即時発音中",
      generating: "リアルタイム生成中",
      completed: "生成完了",
      stopped: "停止済み",
      error: "エラー発生",
    };
    const statusText = statusMap[ng.status] || ng.status || "待機中";
    const engineLabel = fmtEngine(ng.active_backend || "auto");
    if ($("ng-status-pill")) {
      $("ng-status-pill").textContent = `${statusText} / エンジン: ${engineLabel}`;
    }
    if ($("ng-metrics-sub")) {
      const ttft = ng.ttft_ms ? `${Math.round(ng.ttft_ms)} ms` : "-- ms";
      $("ng-metrics-sub").textContent = `初回応答: ${ttft} / ${ng.bars_completed || 0} / ${ng.target_bars || 8} 小節`;
    }
    const abcText = ng.abc_stream_text || ng.abc_text || ng.stream_text || "";
    if ($("ng-abc-console") && abcText) {
      const pre = $("ng-abc-console");
      pre.textContent = abcText;
      pre.scrollTop = pre.scrollHeight;
    }
    const aud = ng.audit || {};
    if ($("ng-guard-summary")) {
      if (Number(aud.beauty_score || 0) > 0) {
        $("ng-guard-summary").textContent = `音楽性監査 ${Number(aud.beauty_score).toFixed(1)}点 / 協和 ${Number(aud.consonance_score || 0).toFixed(0)}% / 平均${Number(aud.avg_polyphony || 0).toFixed(1)}声`;
      } else if (ng.guard_summary) {
        $("ng-guard-summary").textContent = fmtMusic(ng.guard_summary);
      }
    }
    if ($("ng-commentary")) {
      if (ng.commentary_ja) {
        $("ng-commentary").textContent = fmtMusic(ng.commentary_ja);
      } else if (ng.status === "completed") {
        $("ng-commentary").textContent = `${ng.bars_completed || 0}小節の一からの生成が完了（${engineLabel} / 平均${Number(aud.avg_polyphony || 0).toFixed(1)}声部 / 監査 ${Number(aud.beauty_score || 0).toFixed(1)}点）。`;
      } else if (ng.last_error) {
        $("ng-commentary").textContent = `生成警告: ${fmtMusic(ng.last_error)}`;
      }
    }
    const lastCurve = (arr, fallback) =>
      Array.isArray(arr) && arr.length > 0 ? Number(arr[arr.length - 1].val ?? arr[arr.length - 1].value ?? fallback) : Number(fallback ?? 0);
    const p67 = lastCurve(ng.cc67_curve, ng.pedal_cc67);
    const p64 = lastCurve(ng.cc64_curve, ng.pedal_cc64);
    setPedalVisual("ng", p67, p64);

    const ngNotes = ng.events || ng.notes || [];
    if (state.activeView === "notagen") {
      renderGrandStaff($("canvas-notagen-hero"), ngNotes, {
        chords: ng.chord_timeline || [],
        tonality: ng.tonality || ng.key_sig || "D_minor",
        bpm: ng.bpm || 76,
        cc64Curve: ng.cc64_curve || [],
        cc67Curve: ng.cc67_curve || [],
        pedalCc64: p64,
        pedalCc67: p67,
        emptyText: "生成を開始すると、和声ガード済みの両手楽譜が1小節ずつリアルタイムに描画されます",
      });
    }
  }

  // ===========================================================================
  // Interactive Piano Action & Offline AI Dialogue Simulator
  // ===========================================================================
  function triggerOfflineDialogueReply(triggerPitches, modeKey, passHint = null) {
    const pitches = triggerPitches.length ? triggerPitches : [62, 65, 69, 67];
    const root = pitches[0];
    const prevStage = Number(state.stage?.parallel_engine?.reharm_stage || 1);
    const reharmStage = passHint != null ? passHint : ((prevStage % 4) + 1);
    const bass = root - 24 >= 33 ? root - 24 : root - 12;

    const stageConfigs = {
      1: {
        chord: "Dm9",
        cc64: 58,
        cc67: 28,
        layers: { bass_anchor: 0.72, inner_arpeggio: 0.25, counterpoint_obligato: 0.08, upper_harmonics: 0.12 },
        evo: "stage1_transparent_fifth",
        memo: `第1層：単旋律の下へ ${fmtNote(midiToName(bass))} バスと透明な五度を同時並走で配置。`,
        aiOffsets: [
          { p: bass, dt: 0.012, d: 1.85, v: 52, h: "lh" },
          { p: bass + 7, dt: 0.36, d: 1.45, v: 46, h: "lh" },
          { p: bass + 12, dt: 0.92, d: 1.25, v: 50, h: "lh" },
        ],
      },
      2: {
        chord: "BbMaj7#11",
        cc64: 74,
        cc67: 44,
        layers: { bass_anchor: 0.78, inner_arpeggio: 0.72, counterpoint_obligato: 0.32, upper_harmonics: 0.28 },
        evo: "stage2_borrowed_reharmonize",
        memo: `第2層：同一モチーフに借用和音 ${fmtChord("BbMaj7#11")} を張って内声アルペジオで再解釈。`,
        aiOffsets: [
          { p: bass - 4, dt: 0.011, d: 1.95, v: 56, h: "lh" },
          { p: bass + 3, dt: 0.22, d: 1.4, v: 50, h: "lh" },
          { p: bass + 10, dt: 0.48, d: 1.25, v: 52, h: "lh" },
          { p: root - 5, dt: 0.78, d: 1.15, v: 54, h: "rh" },
          { p: root + 9, dt: 1.12, d: 1.1, v: 56, h: "rh" },
        ],
      },
      3: {
        chord: "Gm9/F",
        cc64: 86,
        cc67: 18,
        layers: { bass_anchor: 0.92, inner_arpeggio: 0.85, counterpoint_obligato: 0.82, upper_harmonics: 0.64 },
        evo: "stage3_chromatic_climax",
        memo: `第3層：半音内声と上声反行オブリガートを重ね、高揚ある多声テクスチャへ展開。`,
        aiOffsets: [
          { p: bass - 7, dt: 0.011, d: 2.0, v: 64, h: "lh" },
          { p: bass + 2, dt: 0.2, d: 1.35, v: 58, h: "lh" },
          { p: bass + 9, dt: 0.42, d: 1.25, v: 56, h: "lh" },
          { p: root + 12, dt: 0.34, d: 1.0, v: 66, h: "rh" },
          { p: root + 10, dt: 0.72, d: 1.05, v: 64, h: "rh" },
          { p: root + 15, dt: 1.05, d: 1.2, v: 68, h: "rh" },
        ],
      },
      4: {
        chord: "Dm(add9)",
        cc64: 94,
        cc67: 96,
        layers: { bass_anchor: 0.55, inner_arpeggio: 0.3, counterpoint_obligato: 0.14, upper_harmonics: 0.42 },
        evo: "stage4_una_corda_dissolve",
        memo: `終章：ウナ・コルダ踏み込みで内声の掛留音を解決し、静かな余韻へ着地。`,
        aiOffsets: [
          { p: bass, dt: 0.012, d: 2.3, v: 42, h: "lh" },
          { p: bass + 19, dt: 0.45, d: 1.9, v: 40, h: "rh" },
          { p: root + 14, dt: 0.95, d: 1.8, v: 38, h: "rh" },
        ],
      },
    };
    const cfg = stageConfigs[reharmStage] || stageConfigs[1];
    const isOccupiedGuard = (p) => pitches.some((hp) => Math.abs(hp - p) <= 2);
    const safeAiNotes = cfg.aiOffsets.map((n) => {
      let pitch = n.p;
      while (isOccupiedGuard(pitch) && pitch >= 28) {
        pitch -= 12;
      }
      return {
        pitch,
        onset_s: n.dt,
        duration_s: n.d,
        velocity: n.v,
        hand: n.h,
      };
    });

    const events = [
      ...pitches.map((p, i) => ({ pitch: p, onset_s: i * 0.34, duration_s: 0.75, velocity: 68, hand: "human" })),
      ...safeAiNotes,
    ];

    const rootName = NOTE_NAMES[((root % 12) + 12) % 12] + "m";
    const nextTurn = (state.stage?.turn_id || 0) + 1;
    const hNames = pitches.map((p) => fmtNote(midiToName(p)));
    const monoMsg = cfg.memo;
    state.stage = {
      ...state.stage,
      mode: "piano",
      turn_id: nextTurn,
      turn_revision: nextTurn,
      perception: {
        ...state.stage?.perception,
        f0_hz: midiToFreq(pitches[pitches.length - 1]),
        note_name: midiToName(pitches[pitches.length - 1]),
        pedal_cc64: cfg.cc64,
        pedal_cc67: cfg.cc67,
        breath_gauge: 0.92,
        turn_ready: true,
      },
      output: {
        active_pitches: safeAiNotes.map((n) => n.pitch),
        active_voices: safeAiNotes.length,
        hard_limit: 30,
        pedal_cc64: cfg.cc64,
        pedal_cc67: cfg.cc67,
      },
      parallel_engine: {
        ...(state.stage?.parallel_engine || {}),
        fast_latency_ms: 4.1,
        reharm_stage: reharmStage,
        motif_repeat_count: reharmStage,
        rubato_bpm: 74.5,
        rubato_ratio: 0.98,
        collisions_avoided: Number(state.stage?.parallel_engine?.collisions_avoided || 0) + 1,
        clashes_prevented: Number(state.stage?.parallel_engine?.clashes_prevented || 0) + 1,
        echo_suppressed_count: Number(state.stage?.parallel_engine?.echo_suppressed_count || 0) + pitches.length,
        harmonic_field: {
          active_chord_symbol: cfg.chord,
          tonality: "D_minor",
          reharm_stage: reharmStage,
          evolution_label_ja: cfg.evo,
          director_memo_ja: monoMsg,
          layers: cfg.layers,
          pedals: { cc64: cfg.cc64, cc67: cfg.cc67 },
        },
      },
      intent: {
        act_number: reharmStage,
        tonal_center: rootName,
        chord_progression: [cfg.chord, "A7alt"],
        phrase_function: cfg.evo,
        monologue_ja: monoMsg,
      },
      candidates: [
        {
          candidate_id: "A",
          label_ja: `案A — ${cfg.chord} 同時並走ボイシング`,
          total_score: 0.962,
          adopted: true,
          pitch_range_str: `${fmtNote(midiToName(bass))}–${fmtNote(midiToName(root + 14))}`,
          beauty_summary: `採用: 人間の指先±2半音を回避し、${fmtChord(cfg.chord)} で同時並行レイヤリング (96.2%)`,
          events,
        },
        ...(state.stage?.candidates || []).slice(1, 4),
      ],
      latest_logic_trace: {
        ...(state.stage?.latest_logic_trace || {}),
        turn_id: nextTurn,
        L1_PERCEPTION: {
          mode: "piano",
          note_name: midiToName(pitches[pitches.length - 1]),
          midi_pitch: pitches[pitches.length - 1],
          f0_hz: Number(midiToFreq(pitches[pitches.length - 1]).toFixed(2)),
          detected_chord: cfg.chord,
          articulation: "Cantabile",
          vibrato_cents: 0.0,
          breath_gauge: 0.92,
          turn_ready: true,
          turn_reason: "同時並行並走中",
          nlms_erle_db: 0.0,
          echo_suppressed_count: pitches.length,
          human_notes_pitches: hNames,
        },
        TOKEN_ECON: {
          raw_tokens_est: 440,
          compressed_tokens_est: 96,
          tokens_saved: 344,
          compression_ratio_pct: 78.2,
          compact_context_preview: `chord=${cfg.chord} | pass=${reharmStage} | motif=[${hNames.join(",")}] | bass=${midiToName(bass)}`,
        },
        L2_LOGIC_CHAIN: {
          act_number: reharmStage,
          act_label_ja: `第${reharmStage}層`,
          tonal_center: rootName,
          pedal_strategy: reharmStage === 4 ? "una_corda_soft" : "half_clear",
          damper_cc64_plan: [cfg.cc64, Math.max(40, cfg.cc64 - 14)],
          una_corda_cc67_plan: [cfg.cc67, cfg.cc67 + 4],
          llm_source: "webaudio_demo",
          hypothesis_ja: monoMsg,
        },
        REALIZER_DIFF: {
          raw_note_count: events.length - 1,
          realized_note_count: events.length,
          monophonic_gaps_before_pct: 12.0,
          monophonic_gaps_after_pct: 0.0,
          mono_gaps_fixed_pct: 12.0,
          vertical_clashes_before: 1,
          vertical_clashes_after: 0,
          dissonances_resolved: 1,
          pedal_events_added: 3,
          summary_ja: `指先±2半音衝突 0件・短2度スライド解決 1件・${fmtChord(cfg.chord)} で同時補完`,
        },
        TIMING_BUDGET: {
          perception_ms: 1.8,
          network_rtt_ms: 0.0,
          gpu_infer_ms: 4.1,
          lookahead_ms: 10.0,
          total_response_ms: 4.1,
          backend_source: "webaudio_demo",
        },
      },
    };
    state.inspectedCand[modeKey === "cello" ? "parallel" : modeKey] = "A";
    renderStageViews();

    if (state.monitorAudio && !state.soloHumanOnly) {
      safeAiNotes.forEach((e) => audio.playNote(e.pitch, e.velocity, e.duration_s, { delayS: e.onset_s, cc64: cfg.cc64, cc67: cfg.cc67 }));
    }
  }

  let offlineReplyTimer = null;
  const recentHumanQueue = [];

  function handleHumanPianoKey(midi, velocity = 72) {
    state.browserHumanKeys.set(midi, performance.now() + 550);
    if (state.monitorAudio) {
      audio.playNote(midi, velocity, 0.7, { human: true, cc64: 64 });
    }
    if ($("piano-last-input")) {
      $("piano-last-input").textContent = `人間の打鍵: ${fmtNote(midiToName(midi))} (音量 ${velocity} / ±2半音保護)`;
    }
    renderPianoKeyboard();

    if (LIVE_MODE) {
      postJson("/api/stage/human_note", {
        pitch: midi,
        velocity,
        duration_s: 0.48,
        from_browser: true,
      });
    } else {
      recentHumanQueue.push(midi);
      if (recentHumanQueue.length > 5) recentHumanQueue.shift();
      clearTimeout(offlineReplyTimer);
      offlineReplyTimer = setTimeout(() => {
        triggerOfflineDialogueReply(recentHumanQueue.slice(-4), state.activeView === "parallel" ? "parallel" : "piano");
      }, 120);
    }
  }

  function auditionCandidateEvents(modeKey) {
    const candidates = state.stage?.candidates || [];
    const cid = state.inspectedCand[modeKey] || state.inspectedCand.parallel;
    const cand = candidates.find((c) => c.candidate_id === cid) || candidates[0];
    if (!cand || !cand.events?.length) return;
    audio.stopAll();
    const t0 = Math.min(...cand.events.map((e) => Number(e.onset_s ?? e.t ?? 0)));
    cand.events.forEach((raw) => {
      const n = normNote(raw);
      if (!n) return;
      if (state.soloHumanOnly && n.h !== "human") return;
      audio.playNote(n.p, n.v, n.d, {
        delayS: Math.max(0, n.t - t0),
        human: n.h === "human",
        cc64: 72,
        cc67: 36,
      });
    });
  }

  // ===========================================================================
  // Mode 3: Offline ABC Streaming Simulation (for static GitHub Pages showcase)
  // ===========================================================================
  function stopOfflineNotaGen() {
    if (state.notagen.simTimer) {
      clearInterval(state.notagen.simTimer);
      state.notagen.simTimer = null;
    }
    state.notagen.status = "stopped";
    renderNotaGenView(state.notagen);
  }

  function startOfflineNotaGen(keySig, targetBars, seedText) {
    stopOfflineNotaGen();
    const rootByKeys = { Dm: 62, Cm: 60, Am: 57, F: 65, C: 60, Eb: 63 };
    const root = rootByKeys[keySig] || 62;
    const isMin = keySig.endsWith("m");
    const scale = isMin ? [0, 2, 3, 5, 7, 8, 10, 12] : [0, 2, 4, 5, 7, 9, 11, 12];
    const barChords = [
      [0, 2, 4],
      [3, 5, 7],
      [4, 6, 8],
      [0, 2, 4],
    ];

    state.notagen = {
      ...state.notagen,
      status: "streaming",
      active_backend: "browser_abc_demo",
      bars_completed: 0,
      target_bars: targetBars,
      ttft_ms: 48,
      key_sig: keySig,
      abc_text: `X:1\nT:Live Demo (${seedText})\nM:4/4\nL:1/8\nK:${keySig}\n`,
      notes: [],
      guard_summary: "和声・声部連結ガード監視中",
      commentary_ja: "種モチーフを受け取り、1小節ずつABC記譜法と両手ポリフォニーを生成・検証しています。",
      pedal_cc64: 76,
      pedal_cc67: 44,
    };
    renderNotaGenView(state.notagen);

    let barIdx = 0;
    state.notagen.simTimer = setInterval(() => {
      barIdx += 1;
      const chordDeg = barChords[(barIdx - 1) % barChords.length];
      const baseT = (barIdx - 1) * 1.6;
      const rhLine = [];
      const lhLine = [];
      const newNotes = [];

      const bassMidi = root - 24 + scale[chordDeg[0] % 7];
      const fifthMidi = bassMidi + 7;
      newNotes.push({ p: bassMidi, t: baseT, d: 1.5, v: 54, h: "lh" });
      newNotes.push({ p: fifthMidi, t: baseT + 0.4, d: 1.1, v: 46, h: "lh" });
      lhLine.push(`${midiToName(bassMidi).replace(/\d/, "")},4`, `${midiToName(fifthMidi).replace(/\d/, "")},4`);

      for (let step = 0; step < 4; step++) {
        const deg = scale[(chordDeg[step % chordDeg.length] + (barIdx % 3)) % scale.length];
        const m = root + deg;
        const harm = m - (step === 0 ? 5 : 4);
        const dt = baseT + step * 0.4;
        newNotes.push({ p: m, t: dt, d: 0.48, v: 64 + (barIdx === targetBars - 1 ? 12 : 0), h: "rh" });
        if (step % 2 === 0) {
          newNotes.push({ p: harm, t: dt, d: 0.72, v: 50, h: "rh" });
        }
        rhLine.push(NOTE_NAMES[m % 12] + "2");
      }

      const cc64 = barIdx === targetBars ? 92 : 76;
      const cc67 = barIdx >= targetBars - 1 ? 88 : 34;

      state.notagen.bars_completed = barIdx;
      state.notagen.pedal_cc64 = cc64;
      state.notagen.pedal_cc67 = cc67;
      state.notagen.notes = [...state.notagen.notes, ...newNotes];
      state.notagen.abc_text += `[V:1] ${rhLine.join(" ")} |\n[V:2] ${lhLine.join(" ")} |\n`;
      state.notagen.guard_summary = `第${barIdx}/${targetBars}小節 検証通過 (不協和対: 0% / 声部連結OK)`;

      if ($("chk-ng-autoplay")?.checked && state.monitorAudio) {
        newNotes.forEach((n) => audio.playNote(n.p, n.v, n.d, { delayS: Math.max(0, n.t - baseT), cc64, cc67 }));
      }

      if (barIdx >= targetBars) {
        clearInterval(state.notagen.simTimer);
        state.notagen.simTimer = null;
        state.notagen.status = "completed";
        state.notagen.commentary_ja = `${targetBars}小節の一からの生成が完了しました。全小節でバス対位線・右手和声補完・左ペダル終止処理が検証済みです。`;
      }
      renderNotaGenView(state.notagen);
    }, 850);
  }

  // ===========================================================================
  // Mode 4: Curated 100-Piece Library, Stem Mixer, X-Ray & Time-Machine
  // ===========================================================================
  function classifyLayer(note) {
    if (note.h === "human" || (note.r || "").includes("cello") || (note.r || "").includes("human")) {
      return "human";
    }
    if (note.h === "lh") return "bass";
    if ((note.r || "").includes("melody")) return "melody";
    return "harmony";
  }

  function isLayerAudible(layerKey) {
    const anySolo = Object.values(state.layers).some((l) => l.solo);
    const layer = state.layers[layerKey];
    if (!layer) return true;
    if (anySolo) return layer.solo && !layer.mute;
    return !layer.mute;
  }

  function renderMixerControls() {
    const list = $("mixer-list");
    if (!list) return;
    const meta = [
      { key: "human", name: "人間・単旋律", desc: "人間が弾く単旋律パート", swatch: "#A8C8E8" },
      { key: "melody", name: "AI 対旋律オブリガート", desc: "上声・反行対旋律パート", swatch: "#EAE6DF" },
      { key: "harmony", name: "AI 内声ハーモニー", desc: "開離アルペジオ・内声和音", swatch: "#D8D3CA" },
      { key: "bass", name: "AI 左手バス支え", desc: "低音バスアンカー・対位線", swatch: "#B4AEA3" },
    ];
    list.innerHTML = "";
    meta.forEach((m) => {
      const st = state.layers[m.key];
      const row = document.createElement("div");
      row.className = "mixer-row";
      row.innerHTML = `
        <div class="mixer-label">
          <span class="mixer-name"><span class="mixer-swatch" style="background:${m.swatch}" aria-hidden="true"></span>${m.name}</span>
          <span class="mixer-desc">${m.desc}</span>
        </div>
        <div class="mixer-btns">
          <button class="btn compact ${st.solo ? "active" : ""}" type="button" data-layer="${m.key}" data-action="solo">SOLO</button>
          <button class="btn compact ${st.mute ? "vermilion active" : ""}" type="button" data-layer="${m.key}" data-action="mute">MUTE</button>
        </div>
      `;
      row.querySelectorAll("button").forEach((btn) => {
        btn.addEventListener("click", () => {
          const act = btn.dataset.action;
          state.layers[m.key][act] = !state.layers[m.key][act];
          renderMixerControls();
        });
      });
      list.appendChild(row);
    });
  }

  function renderLibraryPieceList() {
    const listEl = $("piece-list");
    if (!listEl || !state.catalog) return;
    const q = (state.searchText || "").trim().toLowerCase();
    const pieces = (state.catalog.pieces || []).filter((p) => {
      if (state.activeFilter === "mp3" && !p.showcase_mp3) return false;
      if (state.activeFilter === "cello" && p.mode !== "cello") return false;
      if (state.activeFilter === "piano" && p.mode !== "piano") return false;
      if (state.activeStyle !== "all" && p.lh_texture !== state.activeStyle) return false;
      if (q) {
        const hay = `${p.id} ${p.title_ja} ${p.title_en} ${p.tonality_ja} ${p.tonality}`.toLowerCase();
        if (!hay.includes(q)) return false;
      }
      return true;
    });
    state.filteredPieces = pieces;

    if ($("catalog-stats")) {
      $("catalog-stats").textContent = `${pieces.length} / ${(state.catalog.pieces || []).length}曲`;
    }

    listEl.innerHTML = "";
    pieces.forEach((p) => {
      const btn = document.createElement("button");
      btn.type = "button";
      btn.className = `piece-item ${state.selectedPieceMeta?.id === p.id ? "selected" : ""}`;
      btn.setAttribute("data-piece-id", p.id);
      btn.innerHTML = `
        <div class="piece-item-top">
          <span class="piece-id-tag">#${String(p.index).padStart(3, "0")} · ${p.mode === "cello" ? "並走A" : "並走B"} · ${p.tonality_ja || fmtTonal(p.tonality)}</span>
          ${p.showcase_mp3 ? '<span class="mp3-tag">MP3</span>' : ""}
        </div>
        <div class="piece-title">${fmtMusic(p.title_ja || p.title_en)}</div>
        <div class="piece-meta">
          <span>監査 ${Number(p.beauty_score || 0).toFixed(1)}点 / ${Number(p.avg_polyphony || 0).toFixed(1)}声</span>
          <span>${Math.round(p.duration_s || 0)}秒</span>
        </div>
      `;
      btn.addEventListener("click", () => selectLibraryPiece(p));
      listEl.appendChild(btn);
    });
  }

  function renderLibraryDeliberation(piece) {
    const delib = piece?.deliberation || {};
    if ($("delib-memo")) {
      $("delib-memo").textContent = fmtMusic(delib.monologue_ja || piece?.composer_note_ja || "監査メモはありません。");
    }
    const grid = $("delib-grid");
    if (!grid) return;

    const list = [];
    if (delib.adopted) list.push({ ...delib.adopted, isAdopted: true });
    (delib.rejected || []).forEach((r) => list.push({ ...r, isAdopted: false }));

    const miniOpts = (cand, isAdopted) => ({
      compact: true,
      tonality: piece?.tonality || "D_minor",
      bpm: piece?.bpm || 72,
      chords: (piece?.chord_timeline || []).slice(0, 2),
      rejected: !isAdopted,
      rejectionReason: !isAdopted ? fmtMusic(cand?.tag_ja || "監査基準未達により棄却") : "",
    });

    const slots = Array.from(grid.querySelectorAll(".cand-card"));
    if (slots.length >= 4) {
      slots.forEach((card, idx) => {
        const cand = list[idx];
        const isAdopted = Boolean(cand?.isAdopted);
        card.className = `cand-card ${isAdopted ? "adopted" : "rejected"}`;
        const titleEl = card.querySelector(".cand-title");
        const tagEl = card.querySelector(".cand-tag");
        const mc = card.querySelector(".mini-score-host") || card.querySelector(".mini-canvas");
        if (cand) {
          if (titleEl) titleEl.textContent = fmtMusic(fmtTexture(cand.label_ja || `案${cand.id || idx + 1}`));
          if (tagEl) {
            tagEl.className = `cand-tag ${isAdopted ? "ok" : ""}`;
            tagEl.textContent = `${Number(cand.score || 0).toFixed(1)}点 · ${isAdopted ? "採用" : fmtMusic(cand.tag_ja || "棄却")}`;
          }
          if (mc) requestAnimationFrame(() => renderGrandStaff(mc, cand.notes || [], miniOpts(cand, isAdopted)));
        } else {
          if (titleEl) titleEl.textContent = `案${["A", "B", "C", "D"][idx]}`;
          if (tagEl) tagEl.textContent = "比較データなし";
        }
      });
      return;
    }

    grid.innerHTML = "";
    list.forEach((cand) => {
      const card = document.createElement("div");
      card.className = `cand-card ${cand.isAdopted ? "adopted" : "rejected"}`;
      card.innerHTML = `
        <div class="cand-head">
          <span class="cand-title">${fmtMusic(fmtTexture(cand.label_ja || `案${cand.id}`))}</span>
          <span class="cand-tag ${cand.isAdopted ? "ok" : ""}">${Number(cand.score || 0).toFixed(1)}点 · ${cand.isAdopted ? "採用" : fmtMusic(cand.tag_ja || "棄却")}</span>
        </div>
        <div class="mini-canvas mini-score-host" role="img" aria-label="候補案の大譜表ミニプレビュー"></div>
      `;
      grid.appendChild(card);
      const mc = card.querySelector(".mini-score-host") || card.querySelector(".mini-canvas");
      requestAnimationFrame(() => renderGrandStaff(mc, cand.notes || [], miniOpts(cand, cand.isAdopted)));
    });
  }

  function renderLibraryXray(piece, sec) {
    if (!piece) return;
    const tl = piece.chord_timeline || [];
    const curIdx = Math.max(
      0,
      tl.findIndex((c) => sec >= c.start_s && sec <= c.end_s)
    );
    const cur = tl[curIdx] || tl[0];
    const nxt = tl[curIdx + 1];

    if ($("xray-chord")) $("xray-chord").textContent = cur ? fmtChord(cur.chord) : "--";
    if ($("xray-roman")) $("xray-roman").textContent = cur ? fmtMusic(cur.roman) : "";
    if ($("xray-next")) $("xray-next").textContent = nxt ? `次: ${fmtChord(nxt.chord)}` : "終止";

    const getValAt = (arr, t) => {
      let val = 0;
      for (const item of arr || []) {
        if (item.t <= t) val = item.val;
        else break;
      }
      return val;
    };
    const p67 = getValAt(piece.cc67, sec);
    const p64 = getValAt(piece.cc64, sec);
    if ($("xray-pedal")) $("xray-pedal").textContent = `左ペダル(67)=${p67} · 右ペダル(64)=${p64}`;
    if ($("xray-pedals")) $("xray-pedals").textContent = `${p67} / ${p64}`;

    const activeNow = (piece.notes || []).filter((n) => sec >= n.t && sec <= n.t + n.d).length;
    if ($("xray-poly")) $("xray-poly").textContent = `${activeNow} 声`;

    const aud = piece.audit || {};
    if ($("xray-audit")) $("xray-audit").textContent = `${Number(aud.beauty_score || 0).toFixed(1)}%`;

    const strip = $("chord-strip");
    if (strip && tl.length) {
      const pid = String(piece.id || "");
      if (strip.dataset.pieceId !== pid || strip.children.length !== Math.min(16, tl.length)) {
        strip.dataset.pieceId = pid;
        strip.innerHTML = "";
        tl.slice(0, 16).forEach((ch, idx) => {
          const chip = document.createElement("button");
          chip.type = "button";
          chip.className = "chord-chip";
          chip.textContent = fmtChord(ch.chord);
          chip.dataset.idx = String(idx);
          chip.addEventListener("click", () => seekLibraryTo(ch.start_s));
          strip.appendChild(chip);
        });
      }
      Array.from(strip.children).forEach((el, idx) => {
        el.classList.toggle("now", idx === curIdx);
      });
    }

    const barsEl = $("audit-bars");
    if (barsEl && aud.beauty_score != null && !barsEl.dataset.renderedForId) {
      barsEl.dataset.renderedForId = piece.id;
      const items = [
        ["総合美観", aud.beauty_score],
        ["協和度", aud.consonance_score],
        ["声部充実", aud.polyphony_score],
        ["旋律歌謡", aud.melody_cantabile_score],
        ["ペダル清澄", aud.pedal_cleanliness_score],
      ];
      barsEl.innerHTML = items
        .map(
          ([lbl, val]) => `
          <div class="audit-bar-item">
            <div>${lbl}: ${Number(val || 0).toFixed(0)}%</div>
            <div class="audit-bar-bg"><div class="audit-bar-fill" style="width:${clamp(Number(val || 0), 0, 100)}%"></div></div>
          </div>`
        )
        .join("");
    }
  }

  function renderLibraryFrame(sec) {
    const piece = state.pieceData;
    if (!piece) return;
    const dur = Math.max(1, Number(piece.duration_s || 45));
    const clamped = clamp(sec, 0, dur);
    if ($("time-readout")) $("time-readout").textContent = `${formatTime(clamped)} / ${formatTime(dur)}`;
    if ($("seek-slider")) $("seek-slider").value = String(Math.round((clamped / dur) * 1000));

    // VU decay
    audio.lastLevelDb = Math.max(-58, audio.lastLevelDb - 1.2);
    const vuPct = clamp(((audio.lastLevelDb + 58) / 58) * 100, 0, 100);
    if ($("vu-fill")) $("vu-fill").style.width = `${vuPct}%`;
    if ($("vu-db")) $("vu-db").textContent = audio.lastLevelDb <= -55 ? "無音" : `${audio.lastLevelDb.toFixed(0)} dB`;

    const winStart = Math.max(0, clamped - 3.0);
    const winEnd = Math.min(dur, winStart + 9.5);
    renderGrandStaff($("score-canvas"), piece.notes || [], {
      winStart,
      winEnd,
      playheadSec: clamped,
      tonality: piece.tonality || "D_minor",
      bpm: piece.bpm || 72,
      cc64Curve: piece.cc64 || [],
      cc67Curve: piece.cc67 || [],
      chords: piece.chord_timeline || [],
    });
    renderLibraryXray(piece, clamped);
  }

  function stopLibraryPlayback() {
    state.libPlaying = false;
    if (state.libRafId) {
      cancelAnimationFrame(state.libRafId);
      state.libRafId = null;
    }
    audio.stopAll();
    if ($("btn-play")) $("btn-play").textContent = "再生";
    const mp3 = $("mp3-player");
    if (mp3 && !mp3.paused) {
      mp3.pause();
    }
  }

  function seekLibraryTo(sec) {
    const piece = state.pieceData;
    if (!piece) return;
    const dur = Number(piece.duration_s || 45);
    state.libCursorSec = clamp(sec, 0, dur);
    const notes = piece.notes || [];
    state.libTriggeredIdx = notes.findIndex((n) => n.t >= state.libCursorSec);
    if (state.libTriggeredIdx < 0) state.libTriggeredIdx = notes.length;
    if (state.libPlaying) {
      audio.stopAll();
      state.libStartPerfMs = performance.now() - state.libCursorSec * 1000;
    }
    renderLibraryFrame(state.libCursorSec);
  }

  function stepLibraryLoop() {
    if (!state.libPlaying || !state.pieceData) return;
    const elapsed = (performance.now() - state.libStartPerfMs) / 1000;
    const dur = Number(state.pieceData.duration_s || 45);
    const notes = state.pieceData.notes || [];

    while (state.libTriggeredIdx < notes.length) {
      const raw = notes[state.libTriggeredIdx];
      if (raw.t > elapsed + 0.04) break;
      const n = normNote(raw);
      if (n && isLayerAudible(classifyLayer(n)) && state.monitorAudio) {
        audio.playNote(n.p, n.v, n.d, {
          human: n.h === "human",
          cc64: 72,
          cc67: 36,
        });
      }
      state.libTriggeredIdx += 1;
    }

    state.libCursorSec = elapsed;
    renderLibraryFrame(elapsed);

    if (elapsed >= dur) {
      stopLibraryPlayback();
      seekLibraryTo(0);
      return;
    }
    state.libRafId = requestAnimationFrame(stepLibraryLoop);
  }

  function startLibraryPlayback() {
    if (!state.pieceData) return;
    audio.ensure();
    state.libPlaying = true;
    if ($("btn-play")) $("btn-play").textContent = "一時停止";
    const notes = state.pieceData.notes || [];
    state.libTriggeredIdx = notes.findIndex((n) => n.t >= state.libCursorSec);
    if (state.libTriggeredIdx < 0) state.libTriggeredIdx = 0;
    state.libStartPerfMs = performance.now() - state.libCursorSec * 1000;
    state.libRafId = requestAnimationFrame(stepLibraryLoop);
  }

  async function selectLibraryPiece(meta) {
    stopLibraryPlayback();
    state.selectedPieceMeta = meta;
    renderLibraryPieceList();

    if (pieceAbortCtrl) {
      try {
        pieceAbortCtrl.abort();
      } catch (_) {}
    }
    pieceAbortCtrl = typeof AbortController !== "undefined" ? new AbortController() : null;
    const signal = pieceAbortCtrl ? pieceAbortCtrl.signal : undefined;

    const jsonUrl = LIVE_MODE
      ? `/api/pieces/${meta.id}`
      : `./data/pieces/${meta.id}.json`;
    const piece = await fetchJson(jsonUrl, signal ? { signal } : {});
    if (!piece || (signal && signal.aborted) || state.selectedPieceMeta?.id !== meta.id) return;

    state.pieceData = piece;
    state.libCursorSec = 0;
    if ($("audit-bars")) delete $("audit-bars").dataset.renderedForId;

    if ($("work-title")) $("work-title").textContent = fmtMusic(piece.title_ja || piece.title_en || meta.id);
    if ($("work-subtitle")) {
      $("work-subtitle").textContent = `第${meta.index || piece.index || ""}番 · ピアノ単旋律 × 同時並走AI · テンポ ${piece.bpm || 72} · ${piece.tonality_ja || fmtTonal(piece.tonality)}`;
    }
    if ($("composer-note")) $("composer-note").textContent = fmtMusic(piece.composer_note_ja || "");

    const mp3Name = String(piece.showcase_mp3 || meta.showcase_mp3 || "").replace(/^.*[/\\]/, "");
    const mp3El = $("mp3-player");
    const mp3Stat = $("mp3-status");
    if (mp3El && mp3Name) {
      mp3El.preload = "auto";
      mp3El.src = LIVE_MODE ? `/audio/${mp3Name}` : `./audio/${mp3Name}`;
      mp3El.load();
      if (mp3Stat) mp3Stat.textContent = `スタジオ高音質MP3 (${mp3Name})`;
    } else if (mp3El) {
      mp3El.removeAttribute("src");
      mp3El.load();
      if (mp3Stat) mp3Stat.textContent = "リアルタイムWebAudioシンセ演奏対応";
    }

    renderLibraryDeliberation(piece);
    renderLibraryFrame(0);
  }

  async function initLibraryCatalog() {
    renderMixerControls();
    let cat = await fetchJson(LIVE_MODE ? "/api/catalog" : "./data/catalog_100.json");
    if (!cat && LIVE_MODE) {
      cat = await fetchJson("./data/catalog_100.json");
    }
    if (!cat || !Array.isArray(cat.pieces)) return;
    state.catalog = cat;

    const styleSel = $("style-select");
    if (styleSel) {
      const styles = Array.from(new Set(cat.pieces.map((p) => p.lh_texture).filter(Boolean)));
      styleSel.innerHTML = '<option value="all">全様式</option>';
      styles.forEach((st) => {
        const opt = document.createElement("option");
        opt.value = st;
        opt.textContent = STYLE_LABELS[st] || fmtTexture(st);
        styleSel.appendChild(opt);
      });
    }

    renderLibraryPieceList();
    if (cat.pieces.length > 0) {
      const firstMp3 = cat.pieces.find((p) => p.showcase_mp3) || cat.pieces[0];
      await selectLibraryPiece(firstMp3);
    }
  }

  // ===========================================================================
  // Top-Level 4-Mode View Switching
  // ===========================================================================
  function syncMobileAccordions() {
    const isMobile = window.innerWidth <= 768;
    if (state._lastMobileLayout === isMobile) return;
    state._lastMobileLayout = isMobile;
    document.querySelectorAll(".mobile-accordion").forEach((det) => {
      if (isMobile) det.removeAttribute("open");
      else det.setAttribute("open", "");
    });
    if ($("diag-hud-bar") && $("btn-diag-toggle")) {
      state.diagVisible = !isMobile;
      $("diag-hud-bar").hidden = isMobile;
      $("btn-diag-toggle").classList.toggle("active", !isMobile);
      $("btn-diag-toggle").setAttribute("aria-pressed", isMobile ? "false" : "true");
    }
  }

  function switchModeView(targetView) {
    state.activeView = targetView;
    const views = ["parallel", "piano", "notagen", "library"];
    views.forEach((v) => {
      const tab = $(`mode-tab-${v}`);
      const panel = $(`view-${v}`);
      const active = v === targetView;
      if (tab) tab.setAttribute("aria-selected", active ? "true" : "false");
      if (panel) panel.hidden = !active;
    });
    document.querySelectorAll(".mobile-nav-btn[data-mode-view]").forEach((btn) => {
      btn.setAttribute("aria-selected", btn.dataset.modeView === targetView ? "true" : "false");
    });

    if (LIVE_MODE && (targetView === "parallel" || targetView === "piano")) {
      postJson("/api/stage/mode", { mode: "piano" });
    }

    requestAnimationFrame(() => {
      renderStageViews();
      if (targetView === "library") renderLibraryFrame(state.libCursorSec);
      if (targetView === "piano") renderPianoKeyboard();
    });
  }

  function toggleProjectionClean(forceState) {
    state.projectionClean = forceState != null ? Boolean(forceState) : !state.projectionClean;
    const shell = $("studio-shell");
    if (shell) shell.classList.toggle("projection-clean", state.projectionClean);
    requestAnimationFrame(() => {
      renderStageViews();
      if (state.activeView === "library") renderLibraryFrame(state.libCursorSec);
    });
  }

  // ===========================================================================
  // Live WebSocket (60fps Stage Sync)
  // ===========================================================================
  function connectLiveSocket() {
    if (!LIVE_MODE) return;
    let closedByUnload = false;
    window.addEventListener("beforeunload", () => {
      closedByUnload = true;
      if (state.ws) state.ws.close();
    });

    const openWs = () => {
      const proto = location.protocol === "https:" ? "wss:" : "ws:";
      const ws = new WebSocket(`${proto}//${location.host}/ws/stage`);
      state.ws = ws;
      ws.onopen = () => {
        state.wsConnected = true;
        renderDiagnosticHud();
      };
      ws.onmessage = (ev) => {
        try {
          const data = JSON.parse(ev.data);
          if (!state.hasLiveSync) {
            state.hasLiveSync = true;
            state.lastTurnRevision = -999;
            state.userPinnedCand.parallel = null;
            state.userPinnedCand.piano = null;
          }
          state.stage = data;
          renderStageViews();
        } catch (_) {}
      };
      ws.onclose = () => {
        state.wsConnected = false;
        renderDiagnosticHud();
        if (!closedByUnload) {
          setTimeout(openWs, 1500);
        }
      };
      ws.onerror = () => {
        ws.close();
      };
    };
    openWs();

    fetchJson("/api/stage/state").then((data) => {
      if (data) {
        if (!state.hasLiveSync) {
          state.hasLiveSync = true;
          state.lastTurnRevision = -999;
          state.userPinnedCand.parallel = null;
          state.userPinnedCand.piano = null;
        }
        state.stage = data;
        renderStageViews();
      }
    });
  }

  // ===========================================================================
  // Wire All DOM Event Handlers
  // ===========================================================================
  function bindEvents() {
    // 4-Mode Tabs (Desktop + Mobile Bottom Navigation)
    document.querySelectorAll(".mode-tab[data-mode-view], .mobile-nav-btn[data-mode-view]").forEach((btn) => {
      btn.addEventListener("click", () => switchModeView(btn.dataset.modeView));
    });

    // Global Topbar Actions
    $("btn-onboarding-close")?.addEventListener("click", () => {
      if ($("onboarding-banner")) $("onboarding-banner").hidden = true;
    });

    $("btn-diag-toggle")?.addEventListener("click", () => {
      state.diagVisible = !state.diagVisible;
      if ($("diag-hud-bar")) $("diag-hud-bar").hidden = !state.diagVisible;
      $("btn-diag-toggle").classList.toggle("active", state.diagVisible);
      $("btn-diag-toggle").setAttribute("aria-pressed", state.diagVisible ? "true" : "false");
    });

    const openHelpModal = () => {
      const modal = $("help-modal");
      if (!modal) return;
      lastFocusedBeforeHelp = document.activeElement;
      modal.hidden = false;
      requestAnimationFrame(() => {
        $("btn-help-close")?.focus();
      });
    };
    const closeHelpModal = () => {
      const modal = $("help-modal");
      if (!modal || modal.hidden) return;
      modal.hidden = true;
      if (lastFocusedBeforeHelp && document.contains(lastFocusedBeforeHelp) && typeof lastFocusedBeforeHelp.focus === "function") {
        lastFocusedBeforeHelp.focus();
      } else {
        $("btn-help")?.focus();
      }
      lastFocusedBeforeHelp = null;
    };

    $("btn-help")?.addEventListener("click", openHelpModal);
    $("btn-help-close")?.addEventListener("click", closeHelpModal);
    $("help-modal")?.addEventListener("click", (e) => {
      if (e.target === $("help-modal")) closeHelpModal();
    });
    $("help-modal")?.addEventListener("keydown", (e) => {
      if (e.key !== "Tab") return;
      const modal = $("help-modal");
      if (!modal || modal.hidden) return;
      const focusables = Array.from(
        modal.querySelectorAll('a[href], button:not([disabled]), input:not([disabled]), select:not([disabled]), textarea:not([disabled]), [tabindex]:not([tabindex="-1"])')
      );
      if (!focusables.length) return;
      const first = focusables[0];
      const last = focusables[focusables.length - 1];
      if (e.shiftKey && document.activeElement === first) {
        e.preventDefault();
        last.focus();
      } else if (!e.shiftKey && document.activeElement === last) {
        e.preventDefault();
        first.focus();
      }
    });

    $("sel-hybrid-mode")?.addEventListener("change", (e) => {
      if (LIVE_MODE) {
        postJson("/api/stage/hybrid_mode", { mode: e.target.value }).then((res) => {
          if (res?.hybrid && state.stage) {
            state.stage.hybrid = res.hybrid;
            renderStageViews();
          }
        });
      }
    });

    $("btn-field-record")?.addEventListener("click", () => {
      if (!LIVE_MODE) return;
      const isActive = Boolean(state.stage?.field_recorder?.active);
      const url = isActive ? "/api/stage/recorder/stop" : "/api/stage/recorder/start";
      postJson(url, { label: "studio_session" }).then((res) => {
        if (res && state.stage) {
          state.stage.field_recorder = {
            ...(state.stage.field_recorder || {}),
            ...(res.field_recorder || res),
          };
          renderStageViews();
        }
      });
    });

    $("btn-proj-f10")?.addEventListener("click", () => toggleProjectionClean(true));
    $("btn-proj-exit")?.addEventListener("click", () => toggleProjectionClean(false));

    $("btn-audio-monitor")?.addEventListener("click", () => {
      state.monitorAudio = !state.monitorAudio;
      audio.setMuted(!state.monitorAudio);
      $("btn-audio-monitor").classList.toggle("active", state.monitorAudio);
      $("btn-audio-monitor").setAttribute("aria-pressed", state.monitorAudio ? "true" : "false");
      $("btn-audio-monitor").textContent = `PC音声: ${state.monitorAudio ? "ON" : "OFF"}`;
      if (LIVE_MODE) postJson("/api/stage/audio_monitor", { enabled: state.monitorAudio });
    });

    $("btn-conn-mode")?.addEventListener("click", () => {
      if (!LIVE_MODE) {
        alert("GitHub Pages 公開デモ版では WebAudio と収録MP3で再生されます。ローカルPCの stage_server 起動時に実機接続へ切り替えできます。");
        return;
      }
      const nextProd = !state.connProduction;
      postJson("/api/stage/connection_mode", { production_mode: nextProd });
    });

    const handlePanic = () => {
      audio.stopAll();
      stopLibraryPlayback();
      stopOfflineNotaGen();
      if (LIVE_MODE) {
        postJson("/api/stage/panic", {});
        postJson("/api/notagen/stop", {});
      }
    };
    $("btn-panic")?.addEventListener("click", handlePanic);

    // Solo Human vs AI Layer 1-click comparison toggle
    const handleSoloToggle = async () => {
      state.soloHumanOnly = !state.soloHumanOnly;
      state.layers.human.solo = state.soloHumanOnly;
      renderMixerControls();
      if (LIVE_MODE) {
        await postJson("/api/parallel/solo_toggle", { solo_human_only: state.soloHumanOnly });
      }
      renderStageViews();
      auditionCandidateEvents(state.activeView === "piano" ? "piano" : "parallel");
    };
    $("btn-solo-toggle")?.addEventListener("click", handleSoloToggle);
    $("btn-lib-solo-toggle")?.addEventListener("click", () => {
      state.soloHumanOnly = !state.soloHumanOnly;
      state.layers.human.solo = state.soloHumanOnly;
      state.layers.human.mute = false;
      renderMixerControls();
      renderStageViews();
    });

    // Mode [1] Simultaneous Parallel Layering Controls
    $("btn-parallel-demo")?.addEventListener("click", () => {
      if (LIVE_MODE) {
        const nextDemo = !Boolean(state.stage?.demo_enabled);
        postJson("/api/stage/demo", { enabled: nextDemo });
      } else {
        triggerOfflineDialogueReply([62, 65, 69, 67], "parallel");
      }
    });
    $("btn-parallel-turn")?.addEventListener("click", () => {
      if (LIVE_MODE) postJson("/api/stage/turn", {});
      else triggerOfflineDialogueReply([62, 65, 69, 67], "parallel");
    });
    $("btn-parallel-retake")?.addEventListener("click", () => {
      if (LIVE_MODE) postJson("/api/stage/retake", { text: "代理和音と半音内声で別解釈へ再構成" });
      else triggerOfflineDialogueReply([60, 64, 67, 65], "parallel", 2);
    });
    $("btn-parallel-reset")?.addEventListener("click", () => {
      if (LIVE_MODE) postJson("/api/parallel/reset", {});
      else {
        state.stage = createDefaultOfflineStage("piano");
        renderStageViews();
      }
    });
    $("btn-parallel-save")?.addEventListener("click", async () => {
      const res = await postJson("/api/stage/synthesize_work", { play_audio: false });
      showExportToast("parallel-export-toast", res);
    });
    $("btn-parallel-directive")?.addEventListener("click", () => {
      const text = $("inp-parallel-directive")?.value?.trim();
      if (!text) return;
      if (LIVE_MODE) postJson("/api/stage/directive", { text });
      else triggerOfflineDialogueReply([62, 65, 69, 67], "parallel");
    });
    $("sel-parallel-preset")?.addEventListener("change", (e) => {
      if (LIVE_MODE) postJson("/api/stage/preset", { preset: e.target.value });
    });
    $("btn-parallel-audition")?.addEventListener("click", () => auditionCandidateEvents("parallel"));

    document.querySelectorAll("[data-parallel-phrase]").forEach((btn) => {
      const map = {
        pass1: {
          pass: 1,
          notes: [
            { pitch: 62, duration_s: 0.48, velocity: 66 },
            { pitch: 65, duration_s: 0.48, velocity: 70 },
            { pitch: 69, duration_s: 0.52, velocity: 74 },
            { pitch: 67, duration_s: 0.85, velocity: 68 },
          ],
        },
        pass2: {
          pass: 2,
          notes: [
            { pitch: 62, duration_s: 0.48, velocity: 68 },
            { pitch: 65, duration_s: 0.48, velocity: 74 },
            { pitch: 69, duration_s: 0.52, velocity: 78 },
            { pitch: 67, duration_s: 0.85, velocity: 72 },
          ],
        },
        pass3: {
          pass: 3,
          notes: [
            { pitch: 62, duration_s: 0.45, velocity: 76 },
            { pitch: 65, duration_s: 0.45, velocity: 80 },
            { pitch: 69, duration_s: 0.5, velocity: 86 },
            { pitch: 67, duration_s: 0.9, velocity: 78 },
          ],
        },
      };
      btn.addEventListener("click", () => {
        const spec = map[btn.dataset.parallelPhrase] || map.pass1;
        const phrase = spec.notes;
        if (state.monitorAudio) {
          phrase.forEach((n, idx) => audio.playNote(n.pitch, n.velocity, n.duration_s, { delayS: idx * 0.34, human: true }));
        }
        if (LIVE_MODE) {
          postJson("/api/parallel/melody_phrase", {
            notes: phrase,
            repetition_index: spec.pass,
            wait_deep_loop: true,
            play_audio: Boolean(state.monitorAudio),
          });
        } else {
          triggerOfflineDialogueReply(phrase.map((n) => n.pitch), "parallel", spec.pass);
        }
      });
    });

    // Mode [2] Piano Controls & Canvas Mouse Clicks
    $("btn-piano-live-listen")?.addEventListener("click", () => {
      const cur = state.stage?.live_listening !== false;
      if (LIVE_MODE) postJson("/api/stage/live_listen", { enabled: !cur });
    });
    $("btn-piano-demo-phrase")?.addEventListener("click", () => {
      const phrase = [
        { pitch: 62, duration_s: 0.45, velocity: 68 },
        { pitch: 65, duration_s: 0.45, velocity: 72 },
        { pitch: 69, duration_s: 0.45, velocity: 76 },
        { pitch: 64, duration_s: 0.85, velocity: 70 },
      ];
      phrase.forEach((n, idx) => audio.playNote(n.pitch, n.velocity, n.duration_s, { delayS: idx * 0.32, human: true }));
      if (LIVE_MODE) {
        postJson("/api/stage/human_phrase", { notes: phrase, mode: "piano", auto_turn: true });
      } else {
        triggerOfflineDialogueReply(phrase.map((n) => n.pitch), "piano");
      }
    });
    $("btn-piano-pedal-cue")?.addEventListener("click", () => {
      if (LIVE_MODE) postJson("/api/stage/pedal_cue", { control: 67, value: 96 });
      else triggerOfflineDialogueReply([62, 69, 72], "piano");
    });
    $("btn-piano-turn")?.addEventListener("click", () => {
      if (LIVE_MODE) postJson("/api/stage/turn", {});
      else triggerOfflineDialogueReply([62, 65, 69], "piano");
    });
    $("btn-piano-retake")?.addEventListener("click", () => {
      if (LIVE_MODE) postJson("/api/stage/retake", { text: "ピアノ同士の対話をより精緻に再構成" });
      else triggerOfflineDialogueReply([60, 64, 67, 71], "piano");
    });
    $("btn-piano-save")?.addEventListener("click", async () => {
      const res = await postJson("/api/stage/synthesize_work", { play_audio: false });
      showExportToast("piano-export-toast", res);
    });
    $("btn-piano-directive")?.addEventListener("click", () => {
      const text = $("inp-piano-directive")?.value?.trim();
      if (!text) return;
      if (LIVE_MODE) postJson("/api/stage/directive", { text });
      else triggerOfflineDialogueReply([62, 69], "piano");
    });
    $("sel-piano-preset")?.addEventListener("change", (e) => {
      if (LIVE_MODE) postJson("/api/stage/preset", { preset: e.target.value });
    });
    $("btn-piano-audition")?.addEventListener("click", () => auditionCandidateEvents("piano"));

    $("canvas-piano-keys")?.addEventListener("pointerdown", (e) => {
      const canvas = $("canvas-piano-keys");
      const rect = canvas.getBoundingClientRect();
      const x = e.clientX - rect.left;
      const y = e.clientY - rect.top;
      const hit = pianoKeyHitboxes.find((k) => x >= k.x && x <= k.x + k.w && y >= k.y && y <= k.y + k.h);
      if (hit) handleHumanPianoKey(hit.midi, 76);
    });

    // Mode [3] NotaGen / LLM Live Streaming Controls
    $("btn-ng-start")?.addEventListener("click", async () => {
      const prompt_ja = $("inp-ng-prompt")?.value || "静かな問いかけから始まり、静かに閉じる作品";
      const engine = $("sel-ng-backend")?.value || "auto";
      const key_sig = $("sel-ng-key")?.value || "Dm";
      const tonalityMap = {
        Dm: "D_minor",
        Cm: "C_minor",
        Am: "A_minor",
        F: "F_major",
        C: "C_major",
        Eb: "Eb_major",
      };
      const tonality = tonalityMap[key_sig] || "D_minor";
      const seedRaw = ($("inp-ng-seed")?.value || "D4 F4 A4").trim();
      const bars = Number($("sel-ng-bars")?.value || 8);
      const play_audio = Boolean($("chk-ng-autoplay")?.checked);

      if (LIVE_MODE) {
        const res = await postJson("/api/notagen/start", {
          prompt_ja,
          engine,
          tonality,
          seed_notes: seedRaw,
          bars,
          play_audio,
          blocking: false,
        });
        const ngState = res?.notagen || res;
        if (ngState) {
          state.notagen = ngState;
          if (state.stage) state.stage.notagen = ngState;
          renderNotaGenView(ngState);
        }
      } else {
        startOfflineNotaGen(key_sig, bars, seedRaw);
      }
    });
    $("btn-ng-stop")?.addEventListener("click", () => {
      audio.stopAll();
      if (LIVE_MODE) postJson("/api/notagen/stop", {});
      else stopOfflineNotaGen();
    });
    $("btn-ng-play-audio")?.addEventListener("click", () => {
      const ng = state.stage?.notagen || state.notagen;
      const notes = (ng?.notes || ng?.events || []).map(normNote).filter(Boolean);
      if (!notes.length) return;
      audio.stopAll();
      const t0 = Math.min(...notes.map((n) => n.t));
      notes.forEach((n) => audio.playNote(n.p, n.v, n.d, { delayS: Math.max(0, n.t - t0), cc64: 74, cc67: 38 }));
    });
    $("btn-ng-save")?.addEventListener("click", async () => {
      const res = await postJson("/api/notagen/save_work", {});
      showExportToast("ng-export-toast", res);
    });

    // Mode [4] Library Archive Controls
    $("search-input")?.addEventListener("input", (e) => {
      state.searchText = e.target.value;
      renderLibraryPieceList();
    });
    $("style-select")?.addEventListener("change", (e) => {
      state.activeStyle = e.target.value;
      renderLibraryPieceList();
    });
    document.querySelectorAll(".filter-btn[data-filter]").forEach((btn) => {
      btn.addEventListener("click", () => {
        document.querySelectorAll(".filter-btn").forEach((b) => b.classList.remove("active"));
        btn.classList.add("active");
        state.activeFilter = btn.dataset.filter;
        renderLibraryPieceList();
      });
    });

    $("btn-play")?.addEventListener("click", () => {
      if (state.libPlaying) stopLibraryPlayback();
      else startLibraryPlayback();
    });
    $("btn-stop")?.addEventListener("click", () => {
      stopLibraryPlayback();
      seekLibraryTo(0);
    });
    $("seek-slider")?.addEventListener("input", (e) => {
      const dur = Number(state.pieceData?.duration_s || 45);
      seekLibraryTo((Number(e.target.value) / 1000) * dur);
    });

    $("score-canvas")?.addEventListener("click", (e) => {
      if (!state.pieceData) return;
      const mapped = window.DisklavierScoreEngraver?.xToTime?.($("score-canvas"), e.clientX);
      if (mapped != null && Number.isFinite(mapped)) {
        seekLibraryTo(mapped);
        return;
      }
      const rect = $("score-canvas").getBoundingClientRect();
      const dur = Number(state.pieceData.duration_s || 45);
      const winStart = Math.max(0, state.libCursorSec - 3.0);
      const winEnd = Math.min(dur, winStart + 9.5);
      const ratio = clamp((e.clientX - rect.left - 58) / Math.max(80, rect.width - 80), 0, 1);
      seekLibraryTo(winStart + ratio * (winEnd - winStart));
    });

    const switchTraceSubtab = (prefix, showTrace) => {
      const scoreTab = $(`tab-${prefix}-score`);
      const traceTab = $(`tab-${prefix}-trace`);
      const scorePanel = $(`panel-${prefix}-score`);
      const tracePanel = $(`panel-${prefix}-trace`);
      if (scoreTab) scoreTab.setAttribute("aria-selected", showTrace ? "false" : "true");
      if (traceTab) traceTab.setAttribute("aria-selected", showTrace ? "true" : "false");
      if (scorePanel) scorePanel.hidden = showTrace;
      if (tracePanel) tracePanel.hidden = !showTrace;
      if (showTrace) {
        renderLogicTrace(prefix, state.stage?.latest_logic_trace);
      } else {
        requestAnimationFrame(() => renderStageViews());
      }
    };
    $("tab-parallel-score")?.addEventListener("click", () => switchTraceSubtab("parallel", false));
    $("tab-parallel-trace")?.addEventListener("click", () => switchTraceSubtab("parallel", true));
    $("tab-piano-score")?.addEventListener("click", () => switchTraceSubtab("piano", false));
    $("tab-piano-trace")?.addEventListener("click", () => switchTraceSubtab("piano", true));

    $("tab-score")?.addEventListener("click", () => {
      $("tab-score").setAttribute("aria-selected", "true");
      $("tab-delib").setAttribute("aria-selected", "false");
      $("panel-score").hidden = false;
      $("panel-delib").hidden = true;
      requestAnimationFrame(() => renderLibraryFrame(state.libCursorSec));
    });
    $("tab-delib")?.addEventListener("click", () => {
      $("tab-score").setAttribute("aria-selected", "false");
      $("tab-delib").setAttribute("aria-selected", "true");
      $("panel-score").hidden = true;
      $("panel-delib").hidden = false;
      renderLibraryDeliberation(state.pieceData);
    });

    $("btn-resume-ai")?.addEventListener("click", () => {
      const chord = $("xray-chord")?.textContent || "Dm";
      if ($("inp-ng-seed")) $("inp-ng-seed").value = "D4 F4 A4 C5";
      if ($("inp-ng-prompt")) {
        $("inp-ng-prompt").value = `${state.selectedPieceMeta?.title_ja || "選定曲"} (${chord} 付近) の余韻を継承し、新たな展開を続ける`;
      }
      switchModeView("notagen");
    });

    // Global Keyboard Shortcuts (F10 Projection, Esc Panic/Close, A-K Piano Keys)
    window.addEventListener("keydown", (e) => {
      if (e.key === "F10") {
        e.preventDefault();
        toggleProjectionClean();
        return;
      }
      if (e.key === "Escape") {
        if ($("help-modal") && !$("help-modal").hidden) {
          closeHelpModal();
        } else {
          handlePanic();
        }
        return;
      }
      const tag = (document.activeElement?.tagName || "").toUpperCase();
      if (tag === "INPUT" || tag === "TEXTAREA" || tag === "SELECT") return;

      if (e.code === "Space" && state.activeView === "library") {
        e.preventDefault();
        if (state.libPlaying) stopLibraryPlayback();
        else startLibraryPlayback();
        return;
      }
      if ((state.activeView === "parallel" || state.activeView === "piano") && !e.repeat && PC_KEY_TO_MIDI[e.code] != null) {
        handleHumanPianoKey(PC_KEY_TO_MIDI[e.code], 78);
      }
    });

    let resizeTimer = null;
    window.addEventListener("resize", () => {
      syncMobileAccordions();
      clearTimeout(resizeTimer);
      resizeTimer = setTimeout(() => {
        renderStageViews();
        if (state.activeView === "library") renderLibraryFrame(state.libCursorSec);
        if (state.activeView === "piano") renderPianoKeyboard();
      }, 120);
    });
  }

  // ===========================================================================
  // Bootstrap
  // ===========================================================================
  document.addEventListener("DOMContentLoaded", () => {
    syncMobileAccordions();
    bindEvents();
    initLibraryCatalog();
    renderStageViews();
    if (LIVE_MODE) connectLiveSocket();
  });
})();

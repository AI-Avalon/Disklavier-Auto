/* Sync-Strata x Monophonic Parallel Layering Live Studio Controller */
(function () {
  "use strict";

  const BACKEND_LABELS = {
    sync_strata_live: "Sync-Strata (Sync-M 125B)",
    local_fallback_llm: "ローカル互換LLM",
    theory_director: "内蔵音楽理論フォールバック",
  };

  const pianoMonitor = new window.WebPianoMonitor();
  let latestSnapshot = null;
  let ws = null;
  let scenariosLoaded = false;

  const $ = (id) => document.getElementById(id);

  const NOTE_NAMES = ["C", "C#", "D", "D#", "E", "F", "F#", "G", "G#", "A", "A#", "B"];
  const IS_BLACK = [false, true, false, true, false, false, true, false, true, false, true, false];

  function build88Keyboard() {
    const container = $("piano-keyboard");
    if (!container) return;
    container.innerHTML = "";
    const whiteW = 19;
    let whiteIdx = 0;

    for (let midi = 21; midi <= 108; midi++) {
      const pc = midi % 12;
      const oct = Math.floor(midi / 12) - 1;
      const black = IS_BLACK[pc];
      const keyEl = document.createElement("div");
      keyEl.dataset.pitch = String(midi);

      if (!black) {
        keyEl.className = "key-white";
        keyEl.style.left = `${whiteIdx * whiteW}px`;
        keyEl.style.width = `${whiteW}px`;
        if (pc === 0) {
          keyEl.textContent = `C${oct}`;
        }
        whiteIdx += 1;
      } else {
        keyEl.className = "key-black";
        keyEl.style.left = `${whiteIdx * whiteW - 6}px`;
        keyEl.style.width = "12px";
      }

      const press = (ev) => {
        ev.preventDefault();
        pianoMonitor.ensureContext();
        sendNote(midi, 72, true);
      };
      const release = (ev) => {
        ev.preventDefault();
        sendNote(midi, 0, false);
      };
      keyEl.addEventListener("pointerdown", press);
      keyEl.addEventListener("pointerup", release);
      keyEl.addEventListener("pointerleave", (ev) => {
        if (ev.buttons > 0) release(ev);
      });
      container.appendChild(keyEl);
    }
    container.style.width = `${whiteIdx * whiteW}px`;
  }

  function updateKeyboardHighlights(kb) {
    const container = $("piano-keyboard");
    if (!container || !kb) return;
    const humanSet = new Set(kb.human_held || []);
    const aiSet = new Set(kb.ai_active || []);
    const guardSet = new Set(kb.locked_zone || []);

    container.querySelectorAll("[data-pitch]").forEach((el) => {
      const p = Number(el.dataset.pitch);
      el.classList.remove("human", "ai", "guarded");
      if (humanSet.has(p)) {
        el.classList.add("human");
      } else if (aiSet.has(p)) {
        el.classList.add("ai");
      } else if (guardSet.has(p)) {
        el.classList.add("guarded");
      }
    });
  }

  function renderProgression(field) {
    const wrap = $("progression-steps");
    if (!wrap || !field) return;
    const steps = field.progression || [];
    const activeSym = (field.active_chord && field.active_chord.symbol) || "";
    wrap.innerHTML = steps
      .map((step, idx) => {
        const isAct = step.symbol === activeSym && idx === (field.active_step_idx % Math.max(1, steps.length));
        return `<div class="chord-step ${isAct ? "active" : ""}">
          <span class="chord-roman">${step.roman}</span>
          <span class="chord-symbol">${step.symbol}</span>
        </div>`;
      })
      .join("");
  }

  function renderTraces(traces) {
    const tbody = $("trace-tbody");
    if (!tbody) return;
    const items = (traces || []).slice().reverse();
    if (!items.length) {
      tbody.innerHTML = "<tr><td colspan='5'>演奏待機中（鍵盤またはデモ再生でリアルタイム記録）</td></tr>";
      return;
    }
    tbody.innerHTML = items
      .map((t) => {
        const aiList = (t.ai_notes || []).map((n) => n.note_name).join(" ") || "Solo";
        return `<tr>
          <td class="mono">#${t.seq}</td>
          <td class="mono">${t.human_name} (${t.human_velocity})</td>
          <td class="mono">${t.active_chord_symbol}</td>
          <td class="mono">${aiList}</td>
          <td class="mono">${t.fast_latency_ms} ms / ${t.director_inference_ms} ms</td>
        </tr>`;
      })
      .join("");
  }

  function renderSnapshot(snap) {
    if (!snap) return;
    latestSnapshot = snap;

    const dir = snap.director || {};
    const field = snap.harmonic_field || {};
    const kb = snap.keyboard || {};
    const ped = snap.pedals || {};
    const audit = snap.guard_audit || {};
    const demo = snap.demo || {};

    // Header connection pill
    const dot = $("director-dot");
    const statusText = $("director-status-text");
    const backendLabel = BACKEND_LABELS[dir.active_backend] || dir.active_backend || "待機中";
    if (dot && statusText) {
      dot.classList.remove("live", "fallback");
      dot.classList.add(dir.active_backend === "sync_strata_live" ? "live" : "fallback");
      statusText.textContent = dir.sync_strata_reachable
        ? `${backendLabel} · 接続中`
        : `${backendLabel} · 無停止フェイルオーバー中`;
    }

    // Mode toggle buttons
    const btnSolo = $("btn-mode-solo");
    const btnLayer = $("btn-mode-layer");
    if (btnSolo && btnLayer) {
      btnSolo.classList.toggle("active", !snap.layer_enabled);
      btnLayer.classList.toggle("active", !!snap.layer_enabled);
    }

    // Band 1 meta
    $("meta-tonality").textContent = `${field.tonality || "Dm"} (${field.mode === "major" ? "長調" : "短調"})`;
    $("meta-pass").textContent = `第${field.repetition_pass || 1}周目`;
    $("meta-chord").textContent = (field.active_chord && field.active_chord.symbol) || "Dm";
    const lastTrace = (snap.recent_traces && snap.recent_traces[snap.recent_traces.length - 1]) || null;
    $("meta-bpm").textContent = lastTrace ? `${lastTrace.bpm_est} BPM` : "-- BPM";
    $("meta-poly").textContent = `${kb.polyphony_total || 0} / ${kb.polyphony_limit || 30}`;

    // Grand Staff SVG
    window.StrataGrandStaff.renderGrandStaff(
      $("grand-staff-container"),
      snap.score_frames || [],
      field.key_signature || field.tonality || "Dm",
      kb.human_held || [],
      kb.ai_active || []
    );

    // Independent progression & rejection lane
    renderProgression(field);
    $("rejected-option-text").textContent = `棄却案: ${field.rejected_option_ja || "該当なし"}`;

    // Dual-pedal gauges
    const d64 = Number(ped.damper_cc64 || 0);
    const u67 = Number(ped.una_corda_cc67 || 0);
    $("val-cc64").textContent = `${d64} / 127`;
    $("bar-cc64").style.width = `${Math.round((d64 / 127) * 100)}%`;
    $("val-cc67").textContent = `${u67} / 127`;
    $("bar-cc67").style.width = `${Math.round((u67 / 127) * 100)}%`;
    pianoMonitor.setPedals(d64, u67);

    // Band 2: Always-Visible Thinking Memo & Performance Metrics
    $("memo-analysis").textContent = field.analysis_ja || "単旋律の進行を解析しています。";
    $("memo-pedal").textContent = `ペダル方針: ${(field.pedal && field.pedal.pedal_note_ja) || "--"}`;

    const va = field.voice_allocation || {};
    const setDens = (barId, valId, v) => {
      const pct = Math.round(Math.max(0, Math.min(1, Number(v || 0))) * 100);
      $(barId).style.width = `${pct}%`;
      $(valId).textContent = `${pct}%`;
    };
    setDens("dens-bass-bar", "dens-bass-val", va.bass_anchor_density);
    setDens("dens-inner-bar", "dens-inner-val", va.inner_arpeggio_density);
    setDens("dens-cp-bar", "dens-cp-val", va.counterpoint_obligato_density);
    setDens("dens-upper-bar", "dens-upper-val", va.upper_resonance_density);

    $("met-fast-ms").textContent = `${Number(snap.fast_latency_ms || 0).toFixed(2)} ms`;
    $("met-deep-ms").textContent = dir.last_inference_ms ? `${Number(dir.last_inference_ms).toFixed(0)} ms` : "0.2 ms";
    $("met-tok-s").textContent = dir.last_tokens_per_sec ? `${Number(dir.last_tokens_per_sec).toFixed(1)} tok/s` : "--";
    $("met-jitter").textContent = `${Number(snap.midi_jitter_ms || 0).toFixed(2)} ms`;
    $("met-poly").textContent = `${kb.polyphony_total || 0} / ${kb.polyphony_limit || 30}`;
    $("met-col").textContent = String(audit.collision_avoids || 0);
    $("met-diss").textContent = String(audit.dissonance_avoids || 0);
    $("met-echo").textContent = String(audit.echoes_suppressed || 0);

    renderTraces(snap.recent_traces || []);
    updateKeyboardHighlights(kb);

    // Populate demo scenario list once
    if (!scenariosLoaded && demo.scenarios && demo.scenarios.length) {
      scenariosLoaded = true;
      const sel = $("demo-scenario-select");
      sel.innerHTML = demo.scenarios
        .map((s) => `<option value="${s.id}">${s.title_ja}</option>`)
        .join("");
      sel.value = demo.scenario_id || "d_minor_3pass";
    }
    $("demo-progress-text").textContent = demo.running
      ? `実演デモ再生中 (${demo.step_index}/${demo.total_steps}音)`
      : "停止中（デモ再生またはPCキーボード A-K で入力可能）";

    const midi = snap.midi_io || {};
    $("midi-status-text").textContent = midi.connected
      ? `接続済み: IN=${midi.in_port || "なし"} / OUT=${midi.out_port || "なし"}`
      : "未接続（USB-MIDI不要のWebデモ・Mac試聴モードで動作中）";
  }

  async function apiPost(path, body) {
    const res = await fetch(path, {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify(body || {}),
    });
    return res.json();
  }

  function sendNote(pitch, velocity, isNoteOn) {
    if (isNoteOn) {
      pianoMonitor.noteOn(pitch, velocity, true);
    } else {
      pianoMonitor.noteOff(pitch, false);
    }
    if (ws && ws.readyState === WebSocket.OPEN) {
      ws.send(JSON.stringify({ type: isNoteOn ? "note_on" : "note_off", pitch, velocity }));
    } else {
      apiPost("/api/note", { pitch, velocity, is_note_on: isNoteOn }).then((r) => {
        if (r && r.snapshot) renderSnapshot(r.snapshot);
      });
    }
  }

  function connectWebSocket() {
    const proto = location.protocol === "https:" ? "wss:" : "ws:";
    ws = new WebSocket(`${proto}//${location.host}/ws/live`);
    ws.onmessage = (ev) => {
      try {
        const msg = JSON.parse(ev.data);
        if (msg.type === "snapshot" || msg.type === "trace") {
          if (msg.snapshot) renderSnapshot(msg.snapshot);
        } else if (msg.type === "visual_note" && msg.event) {
          const e = msg.event;
          if (e.kind === "human_on") pianoMonitor.noteOn(e.pitch, e.velocity, true);
          else if (e.kind === "human_off") pianoMonitor.noteOff(e.pitch, false);
          else if (e.kind === "ai_on") pianoMonitor.noteOn(e.pitch, e.velocity, false);
          else if (e.kind === "ai_off") pianoMonitor.noteOff(e.pitch, false);
        }
      } catch (_err) {}
    };
    ws.onclose = () => {
      setTimeout(connectWebSocket, 1500);
    };
  }

  function bindControls() {
    $("btn-mode-solo").addEventListener("click", async () => {
      const snap = await apiPost("/api/mode", { layer_enabled: false });
      renderSnapshot(snap);
    });
    $("btn-mode-layer").addEventListener("click", async () => {
      pianoMonitor.ensureContext();
      const snap = await apiPost("/api/mode", { layer_enabled: true });
      renderSnapshot(snap);
    });

    $("btn-audio-monitor").addEventListener("click", () => {
      pianoMonitor.enabled = !pianoMonitor.enabled;
      if (!pianoMonitor.enabled) pianoMonitor.panic();
      else pianoMonitor.ensureContext();
      $("btn-audio-monitor").textContent = pianoMonitor.enabled
        ? "モニター音源: ON"
        : "モニター音源: OFF";
    });

    $("btn-demo-start").addEventListener("click", async () => {
      pianoMonitor.ensureContext();
      const sid = $("demo-scenario-select").value || "d_minor_3pass";
      const res = await apiPost("/api/demo/start", { scenario_id: sid, loop: true });
      if (res.snapshot) renderSnapshot(res.snapshot);
    });

    $("btn-demo-stop").addEventListener("click", async () => {
      pianoMonitor.panic();
      const res = await apiPost("/api/demo/stop", {});
      if (res.snapshot) renderSnapshot(res.snapshot);
    });

    $("btn-panic").addEventListener("click", async () => {
      pianoMonitor.panic();
      const res = await apiPost("/api/panic", {});
      if (res.snapshot) renderSnapshot(res.snapshot);
      $("director-feedback").textContent = `緊急停止完了 (${res.panic_ms} ms)`;
    });

    $("btn-stage-f10").addEventListener("click", () => {
      document.body.classList.toggle("stage-projection");
      $("btn-stage-f10").textContent = document.body.classList.contains("stage-projection")
        ? "操作パネル復帰 (F10)"
        : "舞台投影切替 (F10)";
    });

    document.addEventListener("keydown", (ev) => {
      if (ev.key === "F10") {
        ev.preventDefault();
        $("btn-stage-f10").click();
        return;
      }
      if (ev.target && ["INPUT", "SELECT", "TEXTAREA"].includes(ev.target.tagName)) return;
      if (ev.repeat) return;
      const KEY_MAP = {
        a: 60, w: 61, s: 62, e: 63, d: 64, f: 65, t: 66, g: 67, y: 68, h: 69, u: 70, j: 71, k: 72,
      };
      const p = KEY_MAP[ev.key.toLowerCase()];
      if (p) {
        pianoMonitor.ensureContext();
        sendNote(p, 72, true);
      }
    });

    document.addEventListener("keyup", (ev) => {
      const KEY_MAP = {
        a: 60, w: 61, s: 62, e: 63, d: 64, f: 65, t: 66, g: 67, y: 68, h: 69, u: 70, j: 71, k: 72,
      };
      const p = KEY_MAP[ev.key.toLowerCase()];
      if (p) sendNote(p, 0, false);
    });

    const syncSlider = (inputId, outId, key, fmt) => {
      const el = $(inputId);
      el.addEventListener("input", () => {
        $(outId).textContent = fmt(el.value);
      });
      el.addEventListener("change", async () => {
        const snap = await apiPost("/api/mode", { [key]: Number(el.value) });
        renderSnapshot(snap);
      });
    };
    syncSlider("slider-density", "val-density", "density_scale", (v) => `${Math.round(v * 100)}%`);
    syncSlider("slider-breath", "val-breath", "breath_sensitivity", (v) => `${Number(v).toFixed(1)}x`);

    $("select-tonality").addEventListener("change", async () => {
      const snap = await apiPost("/api/mode", { tonality: $("select-tonality").value });
      renderSnapshot(snap);
    });

    $("btn-test-director").addEventListener("click", async () => {
      const fb = $("director-feedback");
      fb.textContent = "Sync-Strata 接続・推論計測中...";
      await apiPost("/api/director/configure", {
        sync_strata_url: $("input-strata-url").value.trim(),
        api_key: $("input-strata-key").value.trim(),
        tail_skip: Number($("select-tail-skip").value),
      });
      const res = await apiPost("/api/director/test", { run_inference_probe: true });
      if (res.ok && res.result) {
        fb.textContent = `接続成功: 推論 ${res.result.inference_ms || res.result.models_latency_ms} ms / ${res.result.tokens_per_sec || "--"} tok/s (${res.result.sample_chord || "OK"})`;
      } else {
        fb.textContent = `未到達（自動フォールバック継続中）: ${(res.result && res.result.error) || "タイムアウト"}`;
      }
    });

    $("btn-midi-connect").addEventListener("click", async () => {
      const hint = $("input-midi-hint").value.trim() || "Disklavier";
      const res = await apiPost("/api/midi/connect", { port_hint: hint });
      $("midi-status-text").textContent = res.ok
        ? `接続済み: IN=${res.midi.in_port} / OUT=${res.midi.out_port}`
        : "該当ポート未検出（Web試聴モードで継続）";
    });

    // Mobile Bottom Navigation
    document.querySelectorAll(".mobile-nav button").forEach((btn) => {
      btn.addEventListener("click", () => {
        document.querySelectorAll(".mobile-nav button").forEach((b) => b.classList.remove("active"));
        btn.classList.add("active");
        const target = document.getElementById(btn.dataset.target);
        if (target) target.scrollIntoView({ behavior: "smooth", block: "start" });
      });
    });
  }

  async function init() {
    build88Keyboard();
    bindControls();
    try {
      const res = await fetch("/api/state");
      const snap = await res.json();
      if (snap.config) {
        $("input-strata-url").value = snap.config.sync_strata_url || "http://127.0.0.1:8080/v1";
        $("select-tail-skip").value = String(snap.config.sync_strata_tail_skip ?? 4);
      }
      renderSnapshot(snap);
    } catch (_e) {}
    connectWebSocket();
  }

  document.addEventListener("DOMContentLoaded", init);
})();

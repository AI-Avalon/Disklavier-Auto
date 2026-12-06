/* Strata Live Studio Frontend Controller (WebSocket HUD, 88-key lock view, Solo/Full switch, F10) */
(function () {
  "use strict";

  const WHITE_PCS = new Set([0, 2, 4, 5, 7, 9, 11]);
  const ROUTE_LABELS = {
    tailscale_rtx: "Tailscale RTX",
    cloudflare_rtx: "Cloudflare RTX",
    mac_local: "Mac Local",
  };

  let currentAudioMode = "full";
  let lastPlayedTs = -1;
  let latestSnapshot = null;

  const scenarioSelect = document.getElementById("scenario-select");
  const modeSelect = document.getElementById("mode-select");
  const btnDemo = document.getElementById("btn-demo-toggle");
  const btnAudio = document.getElementById("btn-audio-toggle");
  const btnStageF10 = document.getElementById("btn-stage-f10");
  const btnRestoreF10 = document.getElementById("btn-restore-f10");
  const btnPanic = document.getElementById("btn-panic");

  const elRoute = document.getElementById("val-route");
  const elLatency = document.getElementById("val-latency");
  const elHarmony = document.getElementById("val-harmony");
  const elTempo = document.getElementById("val-tempo");
  const elSafety = document.getElementById("val-safety");
  const elRationale = document.getElementById("val-rationale");
  const elCc67 = document.getElementById("val-cc67");
  const elCc64 = document.getElementById("val-cc64");
  const barCc67 = document.getElementById("bar-cc67");
  const barCc64 = document.getElementById("bar-cc64");
  const staffContainer = document.getElementById("grand-staff-container");
  const kbdContainer = document.getElementById("keyboard-container");

  function buildKeyboardSvg(humanHeld, lockedKeys, aiHeld) {
    if (!kbdContainer) return;
    const hSet = new Set(humanHeld || []);
    const lSet = new Set(lockedKeys || []);
    const aSet = new Set(aiHeld || []);

    const whiteKeys = [];
    const blackKeys = [];
    let whiteIdx = 0;
    const wWidth = 20;
    const bWidth = 12;

    for (let p = 21; p <= 108; p += 1) {
      if (WHITE_PCS.has(p % 12)) {
        whiteKeys.push({ pitch: p, x: whiteIdx * wWidth });
        whiteIdx += 1;
      } else {
        blackKeys.push({ pitch: p, x: whiteIdx * wWidth - bWidth / 2 });
      }
    }

    const totalW = whiteIdx * wWidth;
    const svgNs = "http://www.w3.org/2000/svg";
    const svg = document.createElementNS(svgNs, "svg");
    svg.id = "keyboard-svg";
    svg.setAttribute("viewBox", `0 0 ${totalW} 76`);
    svg.setAttribute("role", "img");
    svg.setAttribute("aria-label", "88鍵盤状態と指先衝突保護範囲");

    whiteKeys.forEach((wk) => {
      const rect = document.createElementNS(svgNs, "rect");
      rect.setAttribute("x", String(wk.x));
      rect.setAttribute("y", "0");
      rect.setAttribute("width", String(wWidth - 1));
      rect.setAttribute("height", "74");
      let fill = "#E4E4E7";
      if (hSet.has(wk.pitch)) fill = "#D94B38";
      else if (aSet.has(wk.pitch)) fill = "#8BA4BC";
      else if (lSet.has(wk.pitch)) fill = "#B45309";
      rect.setAttribute("fill", fill);
      rect.style.cursor = "pointer";
      rect.addEventListener("click", () => sendManualNote(wk.pitch));
      svg.appendChild(rect);
    });

    blackKeys.forEach((bk) => {
      const rect = document.createElementNS(svgNs, "rect");
      rect.setAttribute("x", String(bk.x));
      rect.setAttribute("y", "0");
      rect.setAttribute("width", String(bWidth));
      rect.setAttribute("height", "46");
      let fill = "#27272A";
      if (hSet.has(bk.pitch)) fill = "#D94B38";
      else if (aSet.has(bk.pitch)) fill = "#5B82A6";
      else if (lSet.has(bk.pitch)) fill = "#92400E";
      rect.setAttribute("fill", fill);
      rect.style.cursor = "pointer";
      rect.addEventListener("click", () => sendManualNote(bk.pitch));
      svg.appendChild(rect);
    });

    kbdContainer.innerHTML = "";
    kbdContainer.appendChild(svg);
  }

  function maybePlayWebAudio(snap) {
    if (!snap || !snap.demo_running || !snap.latest) return;
    const f = snap.latest;
    if (f.ts === lastPlayedTs) return;
    lastPlayedTs = f.ts;

    if (window.StrataWebPiano) {
      window.StrataWebPiano.playNote(f.human.pitch, f.human.velocity, f.human.duration_s, 0, 0, true);
      if (currentAudioMode === "full" && Array.isArray(f.ai)) {
        f.ai.forEach((a) => {
          window.StrataWebPiano.playNote(a.pitch, a.velocity, a.duration_s, a.delay_s, f.una_corda_cc67, false);
        });
      }
    }
  }

  function renderSnapshot(snap) {
    if (!snap) return;
    latestSnapshot = snap;
    currentAudioMode = snap.audio_mode || "full";

    btnDemo.textContent = snap.demo_running ? "デモ停止" : "デモ再生";
    btnAudio.textContent = currentAudioMode === "full" ? "試聴: Full (AI伴奏あり)" : "試聴: Solo (単旋律のみ)";

    const dir = snap.director || {};
    if (modeSelect && dir.mode && modeSelect.value !== dir.mode) {
      modeSelect.value = dir.mode;
    }
    const routeText = ROUTE_LABELS[dir.active_route] || dir.active_route || "Mac Local";
    const rttSuffix = dir.last_rtt_ms > 0 ? ` (${dir.last_rtt_ms.toFixed(0)}ms)` : "";
    const fallbackSuffix = dir.failover_active ? " [退避中]" : "";
    elRoute.textContent = `${routeText}${rttSuffix}${fallbackSuffix}`;

    const guard = snap.guard || {};
    const avoided = (guard.finger_collisions_prevented || 0) + (guard.m2_collisions_slid || 0);
    elSafety.textContent = `${guard.total_polyphony || 0} / 30音 (保護 ${avoided})`;

    const latest = snap.latest;
    if (latest) {
      elLatency.textContent = `${Number(latest.fast_latency_ms || 0).toFixed(2)} ms`;
      elHarmony.textContent = `${latest.key_label} / ${latest.chord_symbol}`;
      elTempo.textContent = `${Number(latest.estimated_bpm || 76).toFixed(1)} BPM / ${latest.motif_repeat_count}回目`;
      elRationale.textContent = latest.rationale_ja || "";

      const cc67 = latest.una_corda_cc67 || 0;
      const cc64 = latest.damper_cc64 || 0;
      elCc67.textContent = `${cc67} / 127`;
      elCc64.textContent = `${cc64} / 127`;
      barCc67.style.width = `${Math.round((cc67 / 127) * 100)}%`;
      barCc64.style.width = `${Math.round((cc64 / 127) * 100)}%`;

      document.querySelectorAll(".arc-step").forEach((el) => {
        const stNum = Number(el.getAttribute("data-stage"));
        el.classList.toggle("active", stNum === latest.stage);
      });

      if (window.StrataGrandStaff) {
        const frames = snap.frames && snap.frames.length ? snap.frames : [latest];
        window.StrataGrandStaff.render(
          staffContainer,
          frames,
          latest.vex_key_sig || "Dm",
          guard.human_held || [],
          currentAudioMode === "full" ? (guard.ai_held || []) : []
        );
      }
    }

    buildKeyboardSvg(
      guard.human_held || [],
      guard.locked_keys || [],
      currentAudioMode === "full" ? (guard.ai_held || []) : []
    );

    maybePlayWebAudio(snap);
  }

  async function postJson(url, body) {
    const res = await fetch(url, {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify(body || {}),
    });
    return res.json();
  }

  async function sendManualNote(pitch) {
    if (window.StrataWebPiano) {
      window.StrataWebPiano.ensureStarted();
    }
    const resp = await postJson("/api/note", { pitch, velocity: 76, duration_s: 0.65 });
    if (resp && resp.frame && window.StrataWebPiano) {
      const f = resp.frame;
      window.StrataWebPiano.playNote(f.human.pitch, f.human.velocity, f.human.duration_s, 0, 0, true);
      if (currentAudioMode === "full") {
        (f.ai || []).forEach((a) => {
          window.StrataWebPiano.playNote(a.pitch, a.velocity, a.duration_s, a.delay_s, f.una_corda_cc67, false);
        });
      }
    }
    await refreshStatus();
  }

  async function refreshStatus() {
    const res = await fetch("/api/status");
    const snap = await res.json();
    renderSnapshot(snap);
  }

  function toggleStageProjection() {
    document.body.classList.toggle("stage-projection");
    if (latestSnapshot) {
      renderSnapshot(latestSnapshot);
    }
  }

  btnDemo.addEventListener("click", async () => {
    if (window.StrataWebPiano) window.StrataWebPiano.ensureStarted();
    if (latestSnapshot && latestSnapshot.demo_running) {
      await postJson("/api/demo/stop", {});
    } else {
      await postJson("/api/demo/start", { scenario: scenarioSelect.value });
    }
    await refreshStatus();
  });

  btnAudio.addEventListener("click", async () => {
    const nextMode = currentAudioMode === "full" ? "solo" : "full";
    await postJson("/api/audio_mode", { audio_mode: nextMode });
    await refreshStatus();
  });

  modeSelect.addEventListener("change", async () => {
    await postJson("/api/mode", { mode: modeSelect.value });
    await refreshStatus();
  });

  btnPanic.addEventListener("click", async () => {
    if (window.StrataWebPiano) window.StrataWebPiano.stopAll();
    await postJson("/api/panic", {});
    await refreshStatus();
  });

  btnStageF10.addEventListener("click", toggleStageProjection);
  btnRestoreF10.addEventListener("click", toggleStageProjection);
  window.addEventListener("keydown", (ev) => {
    if (ev.key === "F10") {
      ev.preventDefault();
      toggleStageProjection();
    }
  });

  window.addEventListener("resize", () => {
    if (latestSnapshot) renderSnapshot(latestSnapshot);
  });

  function connectWebSocket() {
    const proto = window.location.protocol === "https:" ? "wss:" : "ws:";
    const ws = new WebSocket(`${proto}//${window.location.host}/ws/live`);
    ws.onmessage = (ev) => {
      try {
        renderSnapshot(JSON.parse(ev.data));
      } catch (_e) {
        // Ignore transient parse error
      }
    };
    ws.onclose = () => {
      setTimeout(connectWebSocket, 1200);
    };
  }

  refreshStatus().catch(() => {});
  connectWebSocket();
})();

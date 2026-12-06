/* Static GitHub Pages Synchronized Solo vs Full Showcase Controller */
(function () {
  "use strict";

  const WHITE_PCS = new Set([0, 2, 4, 5, 7, 9, 11]);
  let manifest = null;
  let currentScenario = null;
  let currentTimeline = [];
  let audioMode = "full"; // solo | full
  let rafId = null;

  const scenarioSelect = document.getElementById("demo-scenario");
  const btnPlay = document.getElementById("btn-play");
  const btnAb = document.getElementById("btn-ab-toggle");
  const scrubber = document.getElementById("time-scrubber");
  const elTime = document.getElementById("val-time");
  const elDesc = document.getElementById("val-desc");
  const elMode = document.getElementById("val-mode");
  const elHarmony = document.getElementById("val-harmony");
  const elTempo = document.getElementById("val-tempo");
  const elLatency = document.getElementById("val-latency");
  const elRationale = document.getElementById("val-rationale");
  const elCc67 = document.getElementById("val-cc67");
  const elCc64 = document.getElementById("val-cc64");
  const barCc67 = document.getElementById("bar-cc67");
  const barCc64 = document.getElementById("bar-cc64");
  const staffContainer = document.getElementById("grand-staff-container");
  const kbdContainer = document.getElementById("keyboard-container");

  const audioSolo = document.getElementById("audio-solo");
  const audioFull = document.getElementById("audio-full");
  const dlSoloMid = document.getElementById("dl-solo-mid");
  const dlFullMid = document.getElementById("dl-full-mid");
  const dlSoloMp3 = document.getElementById("dl-solo-mp3");
  const dlFullMp3 = document.getElementById("dl-full-mp3");

  function fmtTime(sec) {
    const s = Math.max(0, Math.floor(sec || 0));
    const m = Math.floor(s / 60);
    const r = s % 60;
    return `${String(m).padStart(2, "0")}:${String(r).padStart(2, "0")}`;
  }

  function applyAudioMuteState() {
    audioSolo.muted = audioMode !== "solo";
    audioFull.muted = audioMode !== "full";
    btnAb.textContent = audioMode === "full" ? "試聴: AI壮大伴奏 (Full)" : "試聴: 単旋律のみ (Solo)";
    elMode.textContent = audioMode === "full" ? "AI壮大伴奏 (Full)" : "単旋律のみ (Solo)";
  }

  function drawKeyboard(humanHeld, lockedKeys, aiHeld) {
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
    svg.setAttribute("aria-label", "88鍵盤状態");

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
      svg.appendChild(rect);
    });

    kbdContainer.innerHTML = "";
    kbdContainer.appendChild(svg);
  }

  function renderAtTime(curTime) {
    if (!currentTimeline.length) return;
    let activeIdx = 0;
    for (let i = 0; i < currentTimeline.length; i += 1) {
      if (currentTimeline[i].time_s <= curTime + 0.05) {
        activeIdx = i;
      } else {
        break;
      }
    }

    const f = currentTimeline[activeIdx];
    const windowFrames = currentTimeline.slice(0, activeIdx + 1);
    const totalDur = Number(audioFull.duration || currentScenario.duration_s || 20);
    scrubber.max = String(totalDur);
    scrubber.value = String(Math.min(totalDur, curTime));
    elTime.textContent = `${fmtTime(curTime)} / ${fmtTime(totalDur)}`;

    elHarmony.textContent = `${f.key_label} / ${f.chord_symbol}`;
    elTempo.textContent = `${Number(f.estimated_bpm || 72).toFixed(1)} BPM / ${f.motif_repeat_count}回目`;
    elLatency.textContent = `${Number(f.fast_latency_ms || 0.2).toFixed(2)} ms`;
    elRationale.textContent = audioMode === "full" ? f.rationale_ja : "単旋律のみ (Solo) を試聴中です。";

    const cc67 = audioMode === "full" ? f.una_corda_cc67 : 0;
    const cc64 = audioMode === "full" ? f.damper_cc64 : 0;
    elCc67.textContent = `${cc67} / 127`;
    elCc64.textContent = `${cc64} / 127`;
    barCc67.style.width = `${Math.round((cc67 / 127) * 100)}%`;
    barCc64.style.width = `${Math.round((cc64 / 127) * 100)}%`;

    document.querySelectorAll(".arc-step").forEach((el) => {
      el.classList.toggle("active", Number(el.getAttribute("data-stage")) === f.stage);
    });

    const hp = f.human.pitch;
    const locked = [hp - 2, hp - 1, hp, hp + 1, hp + 2];
    const aiPitches = audioMode === "full" ? f.ai.map((a) => a.pitch) : [];
    const maskedFrames = audioMode === "full"
      ? windowFrames
      : windowFrames.map((wf) => ({ ...wf, ai: [] }));

    if (window.StrataGrandStaff) {
      window.StrataGrandStaff.render(staffContainer, maskedFrames, f.vex_key_sig || "Dm", [hp], aiPitches);
    }
    drawKeyboard([hp], locked, aiPitches);
  }

  function tick() {
    const activeAudio = audioMode === "full" ? audioFull : audioSolo;
    const cur = activeAudio.currentTime || 0;
    // Keep silent track synchronized within 40ms for instantaneous glitch-free A/B switch
    const otherAudio = audioMode === "full" ? audioSolo : audioFull;
    if (!activeAudio.paused && Math.abs((otherAudio.currentTime || 0) - cur) > 0.06) {
      otherAudio.currentTime = cur;
    }
    renderAtTime(cur);
    if (!activeAudio.paused && !activeAudio.ended) {
      rafId = window.requestAnimationFrame(tick);
    } else {
      btnPlay.textContent = "再生";
      rafId = null;
    }
  }

  async function loadScenario(scenarioId) {
    const sc = manifest.scenarios.find((s) => s.id === scenarioId) || manifest.scenarios[0];
    currentScenario = sc;
    audioSolo.pause();
    audioFull.pause();
    btnPlay.textContent = "再生";

    elDesc.textContent = sc.description;
    audioSolo.src = sc.solo_mp3;
    audioFull.src = sc.full_mp3;
    dlSoloMid.href = sc.solo_midi;
    dlFullMid.href = sc.full_midi;
    dlSoloMp3.href = sc.solo_mp3;
    dlFullMp3.href = sc.full_mp3;

    const resp = await fetch(sc.data_path);
    const json = await resp.json();
    currentTimeline = json.timeline || [];
    applyAudioMuteState();
    renderAtTime(0);
  }

  btnPlay.addEventListener("click", async () => {
    const activeAudio = audioMode === "full" ? audioFull : audioSolo;
    const otherAudio = audioMode === "full" ? audioSolo : audioFull;
    if (activeAudio.paused) {
      otherAudio.currentTime = activeAudio.currentTime || 0;
      await Promise.allSettled([audioSolo.play(), audioFull.play()]);
      btnPlay.textContent = "一時停止";
      if (!rafId) rafId = window.requestAnimationFrame(tick);
    } else {
      audioSolo.pause();
      audioFull.pause();
      btnPlay.textContent = "再生";
    }
  });

  btnAb.addEventListener("click", () => {
    const cur = (audioMode === "full" ? audioFull : audioSolo).currentTime || 0;
    audioMode = audioMode === "full" ? "solo" : "full";
    audioSolo.currentTime = cur;
    audioFull.currentTime = cur;
    applyAudioMuteState();
    renderAtTime(cur);
  });

  scrubber.addEventListener("input", () => {
    const t = Number(scrubber.value || 0);
    audioSolo.currentTime = t;
    audioFull.currentTime = t;
    renderAtTime(t);
  });

  scenarioSelect.addEventListener("change", () => {
    loadScenario(scenarioSelect.value);
  });

  window.addEventListener("resize", () => {
    const cur = (audioMode === "full" ? audioFull : audioSolo).currentTime || 0;
    renderAtTime(cur);
  });

  async function init() {
    const resp = await fetch("./data/manifest.json");
    manifest = await resp.json();
    scenarioSelect.innerHTML = "";
    manifest.scenarios.forEach((sc) => {
      const opt = document.createElement("option");
      opt.value = sc.id;
      opt.textContent = sc.title;
      scenarioSelect.appendChild(opt);
    });
    await loadScenario(manifest.scenarios[0].id);
  }

  init().catch(() => {});
})();

/* Static GitHub Pages Demo Player — Synchronized Solo vs Layered MP3 + VexFlow Grand Staff Replay */
(function () {
  "use strict";

  const KEY_SIG_ALTS = {
    C: {}, Am: {}, F: { b: "b" }, Dm: { b: "b" }, Cm: { b: "b", e: "b", a: "b" },
  };
  const IS_BLACK = [false, true, false, true, false, false, true, false, true, false, true, false];

  let manifest = null;
  let currentScenario = null;
  let mode = "layered"; // solo | layered
  let isPlaying = false;
  let rafId = null;

  const audioSolo = new Audio();
  const audioLayered = new Audio();
  audioSolo.preload = "auto";
  audioLayered.preload = "auto";

  const $ = (id) => document.getElementById(id);

  function buildKeyboard() {
    const kb = $("piano-keyboard");
    if (!kb) return;
    kb.innerHTML = "";
    const w = 19;
    let wi = 0;
    for (let m = 21; m <= 108; m++) {
      const pc = m % 12;
      const oct = Math.floor(m / 12) - 1;
      const el = document.createElement("div");
      el.dataset.pitch = String(m);
      if (!IS_BLACK[pc]) {
        el.className = "key-white";
        el.style.left = `${wi * w}px`;
        el.style.width = `${w}px`;
        if (pc === 0) el.textContent = `C${oct}`;
        wi += 1;
      } else {
        el.className = "key-black";
        el.style.left = `${wi * w - 6}px`;
        el.style.width = "12px";
      }
      kb.appendChild(el);
    }
    kb.style.width = `${wi * w}px`;
  }

  function renderGrandStaff(frames, keySig, activeHuman, activeAi) {
    const container = $("grand-staff-container");
    const VF = window.Vex && window.Vex.Flow;
    if (!container || !VF || !frames.length) return;

    const width = Math.max(760, Math.min(1320, container.clientWidth - 20 || 960));
    const height = 274;
    container.innerHTML = "";
    const renderer = new VF.Renderer(container, VF.Renderer.Backends.SVG);
    renderer.resize(width, height);
    const ctx = renderer.getContext();
    const svg = container.querySelector("svg");
    if (svg) svg.id = "grand-staff-svg";

    const safeKey = KEY_SIG_ALTS[keySig] ? keySig : "Dm";
    const treble = new VF.Stave(24, 22, width - 48).addClef("treble").addKeySignature(safeKey);
    const bass = new VF.Stave(24, 144, width - 48).addClef("bass").addKeySignature(safeKey);
    treble.setStyle({ strokeStyle: "#7A7770", fillStyle: "#ECE8E0" }).setContext(ctx).draw();
    bass.setStyle({ strokeStyle: "#7A7770", fillStyle: "#ECE8E0" }).setContext(ctx).draw();

    new VF.StaveConnector(treble, bass).setType(VF.StaveConnector.type.BRACE).setStyle({ strokeStyle: "#B9B5AC", fillStyle: "#B9B5AC" }).setContext(ctx).draw();
    new VF.StaveConnector(treble, bass).setType(VF.StaveConnector.type.SINGLE_LEFT).setStyle({ strokeStyle: "#7A7770" }).setContext(ctx).draw();
    new VF.StaveConnector(treble, bass).setType(VF.StaveConnector.type.SINGLE_RIGHT).setStyle({ strokeStyle: "#7A7770" }).setContext(ctx).draw();

    const tNotes = [];
    const bNotes = [];
    const keyMap = KEY_SIG_ALTS[safeKey] || {};
    const mT = {};
    const mB = {};

    const parseK = (vk) => {
      const [p, o] = String(vk || "d/4").split("/");
      return { letter: p[0].toLowerCase(), acc: p.slice(1), oct: o, key: `${p[0].toLowerCase()}${p.slice(1)}/${o}` };
    };

    const addAcc = (staveNote, parsedList, state) => {
      parsedList.forEach((p, idx) => {
        const sk = `${p.letter}${p.oct}`;
        const exp = sk in state ? state[sk] : (keyMap[p.letter] || "");
        if ((p.acc || "") !== exp) {
          staveNote.addModifier(new VF.Accidental(p.acc || "n"), idx);
          state[sk] = p.acc || "";
        }
      });
    };

    frames.forEach((fr, idx) => {
      const isLast = idx === frames.length - 1;
      const tList = [];
      const bList = [];
      const hp = parseK(fr.human.vex_key);
      const hCol = isLast && activeHuman === fr.human.pitch ? "#D94B38" : "#ECE8E0";
      (fr.human.pitch >= 60 ? tList : bList).push({ p: hp, pitch: fr.human.pitch, col: hCol, isHuman: true });

      if (mode === "layered") {
        (fr.ai || []).forEach((a) => {
          const ap = parseK(a.vex_key);
          const aCol = isLast && activeAi.has(a.pitch) ? "#D94B38" : "#A8BED4";
          ((a.clef === "bass" || a.pitch < 60) ? bList : tList).push({ p: ap, pitch: a.pitch, col: aCol, isHuman: false });
        });
      }

      const clean = (arr) => {
        const map = new Map();
        arr.forEach((x) => {
          const prev = map.get(x.p.key);
          if (!prev || x.isHuman) map.set(x.p.key, x);
        });
        return Array.from(map.values()).sort((a, b) => a.pitch - b.pitch);
      };

      const tc = clean(tList);
      const bc = clean(bList);

      if (tc.length) {
        const tn = new VF.StaveNote({ clef: "treble", keys: tc.map((x) => x.p.key), duration: "q", auto_stem: true });
        tn.setStyle({ fillStyle: "#ECE8E0", strokeStyle: "#ECE8E0" });
        tc.forEach((x, k) => tn.setKeyStyle(k, { fillStyle: x.col, strokeStyle: x.col }));
        addAcc(tn, tc.map((x) => x.p), mT);
        tNotes.push(tn);
      } else {
        tNotes.push(new VF.StaveNote({ clef: "treble", keys: ["b/4"], duration: "qr" }).setStyle({ fillStyle: "#6E6B64", strokeStyle: "#6E6B64" }));
      }

      if (bc.length) {
        const bn = new VF.StaveNote({ clef: "bass", keys: bc.map((x) => x.p.key), duration: "q", stem_direction: -1 });
        bn.setStyle({ fillStyle: "#A8BED4", strokeStyle: "#A8BED4" });
        bc.forEach((x, k) => bn.setKeyStyle(k, { fillStyle: x.col, strokeStyle: x.col }));
        addAcc(bn, bc.map((x) => x.p), mB);
        bNotes.push(bn);
      } else {
        bNotes.push(new VF.StaveNote({ clef: "bass", keys: ["d/3"], duration: "qr" }).setStyle({ fillStyle: "#6E6B64", strokeStyle: "#6E6B64" }));
      }
    });

    const vt = new VF.Voice({ num_beats: frames.length, beat_value: 4 }).setMode(VF.Voice.Mode.SOFT).addTickables(tNotes);
    const vb = new VF.Voice({ num_beats: frames.length, beat_value: 4 }).setMode(VF.Voice.Mode.SOFT).addTickables(bNotes);
    new VF.Formatter().joinVoices([vt]).joinVoices([vb]).format([vt, vb], Math.max(240, width - 150));
    vt.draw(ctx, treble);
    vb.draw(ctx, bass);
    if (svg) svg.querySelectorAll("text").forEach((el) => { el.style.fontSize = "14px"; });
  }

  function renderFrameAtTime(tSec) {
    if (!currentScenario || !currentScenario.timeline.length) return;
    const tl = currentScenario.timeline;
    let idx = 0;
    for (let i = 0; i < tl.length; i++) {
      if (tl[i].t_s <= tSec) idx = i;
      else break;
    }
    const item = tl[idx];
    const sliceStart = Math.max(0, idx - 7);
    const frames = tl.slice(sliceStart, idx + 1);

    const activeHuman = item.human.pitch;
    const activeAi = new Set(mode === "layered" ? (item.ai || []).map((a) => a.pitch) : []);

    $("meta-tonality").textContent = item.tonality;
    $("meta-pass").textContent = `第${item.repetition_pass}周目`;
    $("meta-chord").textContent = mode === "layered" ? item.chord_symbol : "単旋律 (Solo)";
    $("meta-poly").textContent = `${mode === "layered" ? item.polyphony_total : 1} / 30`;

    renderGrandStaff(frames, item.key_signature || item.tonality, activeHuman, activeAi);

    const progWrap = $("progression-steps");
    progWrap.innerHTML = (item.progression || [])
      .map((s, si) => `<div class="chord-step ${si === (item.active_step_idx % item.progression.length) && mode === "layered" ? "active" : ""}">
        <span>${s.roman}</span> <strong>${s.symbol}</strong>
      </div>`)
      .join("");

    $("rejected-option-text").textContent = `棄却案: ${item.rejected_option_ja}`;
    const d64 = mode === "layered" ? item.damper_cc64 : 0;
    const u67 = mode === "layered" ? item.una_corda_cc67 : 0;
    $("val-cc64").textContent = `${d64} / 127`;
    $("bar-cc64").style.width = `${Math.round((d64 / 127) * 100)}%`;
    $("val-cc67").textContent = `${u67} / 127`;
    $("bar-cc67").style.width = `${Math.round((u67 / 127) * 100)}%`;

    $("memo-analysis").textContent = item.analysis_ja;
    $("memo-pedal").textContent = `ペダル方針: ${item.pedal_note_ja}`;
    $("met-fast-ms").textContent = `${Number(item.fast_latency_ms).toFixed(2)} ms`;
    $("met-deep-ms").textContent = `${Number(item.director_inference_ms).toFixed(0)} ms`;
    $("met-tok-s").textContent = item.director_tok_s ? `${Number(item.director_tok_s).toFixed(1)} tok/s` : "--";

    document.querySelectorAll("#piano-keyboard [data-pitch]").forEach((el) => {
      const p = Number(el.dataset.pitch);
      el.classList.remove("human", "ai");
      if (p === activeHuman) el.classList.add("human");
      else if (activeAi.has(p)) el.classList.add("ai");
    });

    $("playback-time").textContent = `${tSec.toFixed(1)} s / ${Number(currentScenario.duration_s).toFixed(1)} s`;
  }

  function tickPlayback() {
    if (!isPlaying) return;
    const activeAudio = mode === "layered" ? audioLayered : audioSolo;
    renderFrameAtTime(activeAudio.currentTime || 0);
    if (!activeAudio.paused && !activeAudio.ended) {
      rafId = requestAnimationFrame(tickPlayback);
    } else if (activeAudio.ended) {
      isPlaying = false;
      $("btn-play-toggle").textContent = "試聴再生";
    }
  }

  function applyAudioVolumes() {
    audioSolo.volume = mode === "solo" ? 1.0 : 0.0;
    audioLayered.volume = mode === "layered" ? 1.0 : 0.0;
    $("btn-mode-solo").classList.toggle("active", mode === "solo");
    $("btn-mode-layer").classList.toggle("active", mode === "layered");
  }

  async function loadScenario(id) {
    const entry = manifest.scenarios.find((s) => s.id === id) || manifest.scenarios[0];
    const res = await fetch(entry.data_path);
    currentScenario = await res.json();

    isPlaying = false;
    cancelAnimationFrame(rafId);
    audioSolo.pause();
    audioLayered.pause();
    audioSolo.src = currentScenario.solo_mp3;
    audioLayered.src = currentScenario.layered_mp3;
    audioSolo.currentTime = 0;
    audioLayered.currentTime = 0;
    $("btn-play-toggle").textContent = "試聴再生";
    applyAudioVolumes();
    renderFrameAtTime(0.3);
  }

  async function init() {
    buildKeyboard();
    const res = await fetch("./data/manifest.json");
    manifest = await res.json();

    $("badge-backend").textContent = manifest.sync_strata_live_used
      ? "Sync-Strata 125B (Sync-M) 実録デモ"
      : "TheoryDirector 実録デモ";

    const sel = $("scenario-select");
    sel.innerHTML = manifest.scenarios.map((s) => `<option value="${s.id}">${s.title_ja}</option>`).join("");
    sel.addEventListener("change", () => loadScenario(sel.value));

    $("btn-mode-solo").addEventListener("click", () => {
      mode = "solo";
      applyAudioVolumes();
      renderFrameAtTime(audioLayered.currentTime || 0.3);
    });

    $("btn-mode-layer").addEventListener("click", () => {
      mode = "layered";
      applyAudioVolumes();
      renderFrameAtTime(audioLayered.currentTime || 0.3);
    });

    $("btn-play-toggle").addEventListener("click", async () => {
      if (isPlaying) {
        isPlaying = false;
        cancelAnimationFrame(rafId);
        audioSolo.pause();
        audioLayered.pause();
        $("btn-play-toggle").textContent = "試聴再生";
      } else {
        applyAudioVolumes();
        if (audioSolo.ended || audioLayered.ended) {
          audioSolo.currentTime = 0;
          audioLayered.currentTime = 0;
        }
        await Promise.all([audioSolo.play().catch(() => {}), audioLayered.play().catch(() => {})]);
        isPlaying = true;
        $("btn-play-toggle").textContent = "一時停止";
        tickPlayback();
      }
    });

    document.querySelectorAll(".mobile-nav button").forEach((b) => {
      b.addEventListener("click", () => {
        document.querySelectorAll(".mobile-nav button").forEach((x) => x.classList.remove("active"));
        b.classList.add("active");
        const t = document.getElementById(b.dataset.target);
        if (t) t.scrollIntoView({ behavior: "smooth", block: "start" });
      });
    });

    await loadScenario(manifest.scenarios[0].id);
  }

  document.addEventListener("DOMContentLoaded", init);
})();

/* Offline VexFlow 4.2.5 Grand Staff Engraver (Zero-Overlap, Key-Aware Accidentals, Color-Coded Voices) */
(function (global) {
  "use strict";

  const KEY_SIG_ALTERATIONS = {
    C: {}, Am: {},
    F: { b: "b" }, Dm: { b: "b" },
    Bb: { b: "b", e: "b" }, Gm: { b: "b", e: "b" },
    Eb: { b: "b", e: "b", a: "b" }, Cm: { b: "b", e: "b", a: "b" },
    G: { f: "#" }, Em: { f: "#" },
    D: { f: "#", c: "#" }, Bm: { f: "#", c: "#" },
    A: { f: "#", c: "#", g: "#" },
  };

  function parseVexKey(vexKey) {
    // e.g. "bb/4", "c#/5", "d/4"
    const parts = String(vexKey || "d/4").split("/");
    const pitchPart = parts[0] || "d";
    const oct = parts[1] || "4";
    const letter = pitchPart[0].toLowerCase();
    const acc = pitchPart.slice(1);
    return { letter, acc, oct, key: `${letter}${acc}/${oct}` };
  }

  function applyNecessaryAccidentals(staveNote, parsedList, keySig, measureAccidentals) {
    const VF = global.Vex && global.Vex.Flow;
    if (!VF) return;
    const keyMap = KEY_SIG_ALTERATIONS[keySig] || {};
    parsedList.forEach((p, idx) => {
      const stateKey = `${p.letter}${p.oct}`;
      const expected = stateKey in measureAccidentals ? measureAccidentals[stateKey] : (keyMap[p.letter] || "");
      const actual = p.acc || "";
      if (actual !== expected) {
        const sym = actual === "" ? "n" : actual;
        staveNote.addModifier(new VF.Accidental(sym), idx);
        measureAccidentals[stateKey] = actual;
      }
    });
  }

  function renderGrandStaff(containerEl, frames, keySig, activeHumanHeld, activeAiHeld) {
    if (!containerEl) return;
    const VF = global.Vex && global.Vex.Flow;
    if (!VF) {
      containerEl.innerHTML = "<p style='font-size:14px;color:#ECE8E0;'>VexFlow 楽譜エンジンを読み込み中です。</p>";
      return;
    }

    const displayFrames = (frames && frames.length ? frames : []).slice(-8);
    if (!displayFrames.length) {
      containerEl.innerHTML = "<p style='font-size:14px;color:#ECE8E0;'>単旋律を入力すると大譜表が自動彫刻されます。</p>";
      return;
    }

    const width = Math.max(760, Math.min(1380, containerEl.clientWidth - 20 || 960));
    const height = 278;

    containerEl.innerHTML = "";
    const renderer = new VF.Renderer(containerEl, VF.Renderer.Backends.SVG);
    renderer.resize(width, height);
    const ctx = renderer.getContext();
    const svg = containerEl.querySelector("svg");
    if (svg) {
      svg.id = "grand-staff-svg";
      svg.setAttribute("viewBox", `0 0 ${width} ${height}`);
      svg.setAttribute("role", "img");
      svg.setAttribute("aria-label", "リアルタイム大譜表（人間単旋律とAI同時重音）");
    }

    const staveX = 24;
    const staveW = width - 48;
    const trebleStave = new VF.Stave(staveX, 24, staveW);
    const bassStave = new VF.Stave(staveX, 146, staveW);

    const safeKey = KEY_SIG_ALTERATIONS[keySig] ? keySig : "Dm";
    trebleStave.addClef("treble").addKeySignature(safeKey);
    bassStave.addClef("bass").addKeySignature(safeKey);

    trebleStave.setStyle({ strokeStyle: "#7A7770", fillStyle: "#ECE8E0" });
    bassStave.setStyle({ strokeStyle: "#7A7770", fillStyle: "#ECE8E0" });
    trebleStave.setContext(ctx).draw();
    bassStave.setContext(ctx).draw();

    const brace = new VF.StaveConnector(trebleStave, bassStave);
    brace.setType(VF.StaveConnector.type.BRACE);
    brace.setStyle({ strokeStyle: "#B9B5AC", fillStyle: "#B9B5AC" });
    brace.setContext(ctx).draw();

    const lineLeft = new VF.StaveConnector(trebleStave, bassStave);
    lineLeft.setType(VF.StaveConnector.type.SINGLE_LEFT);
    lineLeft.setStyle({ strokeStyle: "#7A7770" });
    lineLeft.setContext(ctx).draw();

    const lineRight = new VF.StaveConnector(trebleStave, bassStave);
    lineRight.setType(VF.StaveConnector.type.SINGLE_RIGHT);
    lineRight.setStyle({ strokeStyle: "#7A7770" });
    lineRight.setContext(ctx).draw();

    const humanHeldSet = new Set(activeHumanHeld || []);
    const aiHeldSet = new Set(activeAiHeld || []);

    const trebleNotes = [];
    const bassNotes = [];
    const measureAccTreble = {};
    const measureAccBass = {};

    displayFrames.forEach((frame, idx) => {
      const isLatest = idx === displayFrames.length - 1;
      const human = frame.human || { pitch: 62, vex_key: "d/4" };
      const aiList = frame.ai || [];

      const trebleItems = [];
      const bassItems = [];

      const hParsed = parseVexKey(human.vex_key);
      const hActive = isLatest && humanHeldSet.has(human.pitch);
      const hColor = hActive ? "#D94B38" : "#ECE8E0";
      const hTarget = human.pitch >= 60 ? trebleItems : bassItems;
      hTarget.push({ parsed: hParsed, pitch: human.pitch, color: hColor, isHuman: true });

      aiList.forEach((ai) => {
        const aParsed = parseVexKey(ai.vex_key);
        const aActive = isLatest && aiHeldSet.has(ai.pitch);
        const aColor = aActive ? "#D94B38" : "#A8BED4";
        const bucket = (ai.clef === "bass" || ai.pitch < 60) ? bassItems : trebleItems;
        bucket.push({ parsed: aParsed, pitch: ai.pitch, color: aColor, isHuman: false });
      });

      // Deduplicate exact same VexFlow key within each staff while keeping priority color
      const dedupeSort = (arr) => {
        const byKey = new Map();
        arr.forEach((item) => {
          const prev = byKey.get(item.parsed.key);
          if (!prev || item.isHuman) byKey.set(item.parsed.key, item);
        });
        return Array.from(byKey.values()).sort((a, b) => a.pitch - b.pitch);
      };

      const tClean = dedupeSort(trebleItems);
      const bClean = dedupeSort(bassItems);

      if (tClean.length) {
        const tn = new VF.StaveNote({
          clef: "treble",
          keys: tClean.map((x) => x.parsed.key),
          duration: "q",
          auto_stem: true,
        });
        tn.setStyle({ fillStyle: "#ECE8E0", strokeStyle: "#ECE8E0" });
        tClean.forEach((x, kIdx) => {
          tn.setKeyStyle(kIdx, { fillStyle: x.color, strokeStyle: x.color });
        });
        applyNecessaryAccidentals(tn, tClean.map((x) => x.parsed), safeKey, measureAccTreble);
        trebleNotes.push(tn);
      } else {
        const restT = new VF.StaveNote({ clef: "treble", keys: ["b/4"], duration: "qr" });
        restT.setStyle({ fillStyle: "#6E6B64", strokeStyle: "#6E6B64" });
        trebleNotes.push(restT);
      }

      if (bClean.length) {
        const bn = new VF.StaveNote({
          clef: "bass",
          keys: bClean.map((x) => x.parsed.key),
          duration: "q",
          stem_direction: -1,
        });
        bn.setStyle({ fillStyle: "#A8BED4", strokeStyle: "#A8BED4" });
        bClean.forEach((x, kIdx) => {
          bn.setKeyStyle(kIdx, { fillStyle: x.color, strokeStyle: x.color });
        });
        applyNecessaryAccidentals(bn, bClean.map((x) => x.parsed), safeKey, measureAccBass);
        bassNotes.push(bn);
      } else {
        const restB = new VF.StaveNote({ clef: "bass", keys: ["d/3"], duration: "qr" });
        restB.setStyle({ fillStyle: "#6E6B64", strokeStyle: "#6E6B64" });
        bassNotes.push(restB);
      }
    });

    const numBeats = displayFrames.length;
    const vTreble = new VF.Voice({ num_beats: numBeats, beat_value: 4 }).setMode(VF.Voice.Mode.SOFT);
    const vBass = new VF.Voice({ num_beats: numBeats, beat_value: 4 }).setMode(VF.Voice.Mode.SOFT);
    vTreble.addTickables(trebleNotes);
    vBass.addTickables(bassNotes);

    const formatWidth = Math.max(240, staveW - 110);
    new VF.Formatter().joinVoices([vTreble]).joinVoices([vBass]).format([vTreble, vBass], formatWidth);

    vTreble.draw(ctx, trebleStave);
    vBass.draw(ctx, bassStave);

    // Ensure every SVG <text> rendered by VexFlow stays >= 13px for accessibility & rule 5
    if (svg) {
      svg.querySelectorAll("text").forEach((el) => {
        el.style.fontSize = "14px";
        el.setAttribute("font-size", "14");
      });
    }
  }

  global.StrataGrandStaff = { renderGrandStaff };
})(window);

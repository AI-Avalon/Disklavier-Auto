/* Offline VexFlow 4.2.5 Grand Staff Engraver (Zero-Overlap, Color-Coded Voices, Responsive) */
(function (global) {
  "use strict";

  const KEY_SIG_ALTERATIONS = {
    C: {}, Am: {},
    F: { b: "b" }, Dm: { b: "b" },
    Bb: { b: "b", e: "b" }, Gm: { b: "b", e: "b" },
    Eb: { b: "b", e: "b", a: "b" }, Cm: { b: "b", e: "b", a: "b" },
    G: { f: "#" }, Em: { f: "#" },
    D: { f: "#", c: "#" }, Bm: { f: "#", c: "#" },
    A: { f: "#", c: "#", g: "#" }, "F#m": { f: "#", c: "#", g: "#" },
    E: { f: "#", c: "#", g: "#", d: "#" }, "C#m": { f: "#", c: "#", g: "#", d: "#" },
  };

  function parseVexKey(vexKey) {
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
      containerEl.innerHTML = "<p style='font-size:14px;color:#F2EFE9;'>楽譜描画エンジンを読み込み中です。</p>";
      return;
    }

    const availW = containerEl.clientWidth || 960;
    const isNarrow = availW < 640;
    const maxFrames = isNarrow ? 4 : 8;
    const displayFrames = (frames && frames.length ? frames : []).slice(-maxFrames);
    if (!displayFrames.length) {
      containerEl.innerHTML = "<p style='font-size:14px;color:#F2EFE9;'>単旋律を入力すると大譜表が自動表示されます。</p>";
      return;
    }

    const width = isNarrow ? Math.max(336, availW - 4) : Math.max(720, Math.min(1360, availW - 8));
    const height = 276;

    containerEl.innerHTML = "";
    const renderer = new VF.Renderer(containerEl, VF.Renderer.Backends.SVG);
    renderer.resize(width, height);
    const ctx = renderer.getContext();
    const svg = containerEl.querySelector("svg");
    if (svg) {
      svg.id = "grand-staff-svg";
      svg.setAttribute("viewBox", `0 0 ${width} ${height}`);
      svg.setAttribute("role", "img");
      svg.setAttribute("aria-label", "リアルタイム大譜表（人間単旋律とAI伴奏）");
    }

    const staveX = isNarrow ? 14 : 24;
    const staveW = width - staveX * 2;
    const trebleStave = new VF.Stave(staveX, 22, staveW);
    const bassStave = new VF.Stave(staveX, 146, staveW);

    const safeKey = KEY_SIG_ALTERATIONS[keySig] ? keySig : "Dm";
    trebleStave.addClef("treble").addKeySignature(safeKey);
    bassStave.addClef("bass").addKeySignature(safeKey);

    ctx.setFillStyle("#D4D0C8");
    ctx.setStrokeStyle("#7A7770");
    trebleStave.setStyle({ strokeStyle: "#7A7770", fillStyle: "#D4D0C8" });
    bassStave.setStyle({ strokeStyle: "#7A7770", fillStyle: "#D4D0C8" });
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
      const hColor = hActive ? "#D94B38" : "#F2EFE9";
      const hTarget = human.pitch >= 60 ? trebleItems : bassItems;
      hTarget.push({ parsed: hParsed, pitch: human.pitch, color: hColor });

      aiList.forEach((aiNote) => {
        const aParsed = parseVexKey(aiNote.vex_key);
        const aActive = isLatest && aiHeldSet.has(aiNote.pitch);
        const isObligato = aiNote.role === "obligato";
        const aColor = aActive ? "#D94B38" : (isObligato ? "#C8A86B" : "#8BA4BC");
        const target = aiNote.pitch >= 60 ? trebleItems : bassItems;
        target.push({ parsed: aParsed, pitch: aiNote.pitch, color: aColor });
      });

      const buildStaveNote = (items, clef, accState) => {
        if (!items.length) {
          const restKey = clef === "treble" ? "b/4" : "d/3";
          const rest = new VF.StaveNote({ clef, keys: [restKey], duration: "qr" });
          rest.setStyle({ fillStyle: "#5A5852", strokeStyle: "#5A5852" });
          return rest;
        }
        items.sort((a, b) => a.pitch - b.pitch);
        // Deduplicate identical keys within one stave chord
        const unique = [];
        const seen = new Set();
        items.forEach((it) => {
          if (!seen.has(it.parsed.key)) {
            seen.add(it.parsed.key);
            unique.push(it);
          }
        });
        const note = new VF.StaveNote({
          clef,
          keys: unique.map((u) => u.parsed.key),
          duration: "q",
          auto_stem: true,
        });
        note.setStyle({ fillStyle: unique[0].color, strokeStyle: "#B9B5AC" });
        unique.forEach((u, keyIdx) => {
          note.setKeyStyle(keyIdx, { fillStyle: u.color, strokeStyle: "#B9B5AC" });
        });
        applyNecessaryAccidentals(note, unique.map((u) => u.parsed), safeKey, accState);
        return note;
      };

      trebleNotes.push(buildStaveNote(trebleItems, "treble", measureAccTreble));
      bassNotes.push(buildStaveNote(bassItems, "bass", measureAccBass));
    });

    const numBeats = displayFrames.length;
    const trebleVoice = new VF.Voice({ num_beats: numBeats, beat_value: 4 }).setStrict(false);
    const bassVoice = new VF.Voice({ num_beats: numBeats, beat_value: 4 }).setStrict(false);
    trebleVoice.addTickables(trebleNotes);
    bassVoice.addTickables(bassNotes);

    const startX = Math.max(trebleStave.getNoteStartX(), bassStave.getNoteStartX());
    const availFormatW = Math.max(140, staveW - (startX - staveX) - 24);
    new VF.Formatter().joinVoices([trebleVoice]).joinVoices([bassVoice]).format([trebleVoice, bassVoice], availFormatW);

    trebleVoice.draw(ctx, trebleStave);
    bassVoice.draw(ctx, bassStave);

    if (svg) {
      svg.querySelectorAll("path").forEach((p) => {
        if (p.closest(".vf-note, .vf-stavenote, .vf-notehead, .vf-stem, .vf-accidental")) return;
        const fill = (p.getAttribute("fill") || "").toLowerCase();
        if (!fill || fill === "black" || fill === "#000" || fill === "#000000") {
          p.setAttribute("fill", "#D4D0C8");
        }
      });
    }
  }

  global.StrataGrandStaff = {
    render: renderGrandStaff,
  };
})(window);

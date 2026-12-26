(function () {
  var reducedMotion = window.matchMedia && window.matchMedia("(prefers-reduced-motion: reduce)").matches;

  function makeWaveform(seed, count, gaps) {
    var out = [];
    var s = seed >>> 0;
    for (var i = 0; i < count; i++) {
      s = (s * 1664525 + 1013904223) >>> 0;
      var frac = i / count;
      var quiet = false;
      for (var k = 0; k < gaps.length; k++) {
        if (frac >= gaps[k][0] && frac <= gaps[k][1]) {
          quiet = true;
          break;
        }
      }
      if (quiet) {
        out.push(0.05);
      } else {
        var r = (s % 1000) / 1000;
        var amp = 0.28 + 0.72 * Math.abs(Math.sin(i * 0.41 + seed)) * (0.55 + 0.45 * r);
        out.push(Number(Math.min(1, Math.max(0.14, amp)).toFixed(2)));
      }
    }
    return out;
  }

  var PRESETS = {
    tokyo: {
      prompt: '"Edit tokyo/ with voiceover.wav. Fast cuts, zoom punches, and a deadpan pause."',
      meta: "1080p · 59.94 fps",
      fps: 59.94,
      duration: 8.0,
      pausedAt: 2.4,
      cuts: [2.0, 4.1, 5.4, 6.4],
      waveform: makeWaveform(19, 80, [[0.66, 0.81]]),
      musicCurve: [
        { t: 0.0, db: -20 },
        { t: 5.3, db: -20 },
        { t: 5.4, db: -60 },
        { t: 6.35, db: -60 },
        { t: 6.48, db: -14 },
        { t: 6.65, db: -20 },
        { t: 8.0, db: -20 }
      ],
      lanes: [
        {
          label: "Titles",
          primary: false,
          clips: [
            { start: 0.15, end: 1.9, text: "TOKYO AT 2AM", role: "title", op: "title.kinetic_captions", delay: 320 },
            { start: 2.1, end: 4.0, text: "(wrong train)", role: "title", op: "title.add", delay: 430 },
            { start: 5.45, end: 6.35, text: "im lost", role: "title", op: "title.add", delay: 560 },
            { start: 6.6, end: 7.9, text: "RAMEN FOUND", role: "title", op: "viral.punch_moment", delay: 640 }
          ]
        },
        {
          label: "Video",
          primary: true,
          clips: [
            { start: 0.0, end: 2.0, text: "shinjuku.mov", sub: "zoom_punch", role: "video", op: "motion.zoom_punch 1.45x", keyAt: 0.75, delay: 40 },
            { start: 2.0, end: 4.1, text: "ticket_gate.mov", sub: "smash_zoom", role: "video", op: "gag.smash_zoom", keyAt: 3.1, delay: 110 },
            { start: 4.1, end: 5.4, text: "alley_rain.mov", sub: "shake", role: "video", op: "motion.shake", delay: 180 },
            { start: 5.4, end: 6.4, text: "black", sub: "audio.drop", role: "gap", op: "audio.drop", delay: 240 },
            { start: 6.4, end: 8.0, text: "ramen_2am.mov", sub: "whip_pan", role: "video", op: "motion.whip_pan", keyAt: 6.7, delay: 300 }
          ]
        },
        {
          label: "Voice",
          primary: false,
          isVoice: true,
          clips: [
            { start: 0.0, end: 5.35, text: "voiceover.wav", role: "voice", op: "audio.voice", delay: 460 },
            { start: 6.45, end: 7.95, text: "voiceover.wav", role: "voice", op: "audio.voice", delay: 540 }
          ]
        },
        {
          label: "Music",
          primary: false,
          isMusic: true,
          clips: [
            { start: 0.0, end: 5.4, text: "night_synth.mp3", sub: "-20 dB", role: "music", op: "audio.duck", delay: 680 },
            { start: 0.85, end: 1.45, text: "boom", role: "sfx", op: "sfx.add", delay: 760 },
            { start: 3.1, end: 3.65, text: "pop", role: "sfx", op: "sfx.add", delay: 800 },
            { start: 6.4, end: 8.0, text: "night_synth.mp3", role: "music", op: "audio.music_add", delay: 720 },
            { start: 6.95, end: 7.65, text: "whoosh", role: "sfx", op: "sfx.add", delay: 840 }
          ]
        }
      ]
    },

    short: {
      prompt: '"Cut espresso.mov into a 9:16 short with word captions and jump cuts."',
      meta: "9:16 · 30 fps",
      fps: 30,
      duration: 7.0,
      pausedAt: 2.1,
      cuts: [1.7, 3.5, 5.2],
      waveform: makeWaveform(47, 74, [[0.23, 0.25], [0.49, 0.51], [0.73, 0.75]]),
      musicCurve: [
        { t: 0.0, db: -22 },
        { t: 6.65, db: -22 },
        { t: 7.0, db: -38 }
      ],
      lanes: [
        {
          label: "Titles",
          primary: false,
          clips: [
            { start: 0.05, end: 1.65, text: "GRIND FINER", role: "title", op: "title.add (hook)", delay: 320 },
            { start: 1.75, end: 3.45, text: "18G IN · 36G OUT", role: "title", op: "title.kinetic_captions", delay: 420 },
            { start: 3.55, end: 5.15, text: "27 SECONDS", role: "title", op: "title.kinetic_captions", delay: 520 },
            { start: 5.25, end: 6.9, text: "NO SOUR SHOT", role: "title", op: "viral.punch_moment", delay: 620 }
          ]
        },
        {
          label: "Video",
          primary: true,
          clips: [
            { start: 0.0, end: 1.7, text: "espresso_hook.mov", sub: "blur_bg", role: "video", op: "look.blur_background", delay: 40 },
            { start: 1.7, end: 3.5, text: "grinder_a.mov", sub: "1.12x jump", role: "video", op: "viral.jump_cut", keyAt: 2.55, delay: 120 },
            { start: 3.5, end: 5.2, text: "extraction.mov", sub: "pop-in card", role: "video", op: "clip.card", keyAt: 3.8, delay: 200 },
            { start: 5.2, end: 7.0, text: "pour_shot.mov", sub: "1.20x punch", role: "video", op: "viral.punch_moment", keyAt: 5.5, delay: 280 }
          ]
        },
        {
          label: "Voice",
          primary: false,
          isVoice: true,
          clips: [
            { start: 0.0, end: 1.66, text: "mic.wav", role: "voice", op: "audio.voice", delay: 460 },
            { start: 1.74, end: 3.46, text: "mic.wav", role: "voice", op: "audio.voice", delay: 510 },
            { start: 3.54, end: 5.16, text: "mic.wav", role: "voice", op: "audio.voice", delay: 560 },
            { start: 5.24, end: 6.95, text: "mic.wav", role: "voice", op: "audio.voice", delay: 610 }
          ]
        },
        {
          label: "Music",
          primary: false,
          isMusic: true,
          clips: [
            { start: 0.0, end: 7.0, text: "lofi_bed.mp3", sub: "-22 dB", role: "music", op: "audio.music_add", delay: 690 },
            { start: 1.75, end: 2.3, text: "tick", role: "sfx", op: "sfx.add", delay: 780 },
            { start: 5.2, end: 5.75, text: "hit", role: "sfx", op: "sfx.add", delay: 840 }
          ]
        }
      ]
    },

    skate: {
      prompt: '"Cut skate/ on the beat to night.mp3 and speed ramp the drop."',
      meta: "9:16 · 60 fps · 120 BPM",
      fps: 60,
      duration: 7.5,
      pausedAt: 3.15,
      cuts: [1.5, 3.0, 4.5, 6.0],
      beatTicks: [0, 0.5, 1.0, 1.5, 2.0, 2.5, 3.0, 3.5, 4.0, 4.5, 5.0, 5.5, 6.0, 6.5, 7.0],
      waveform: makeWaveform(83, 78, []),
      musicCurve: [
        { t: 0.0, db: -12 },
        { t: 2.85, db: -9 },
        { t: 3.0, db: -6 },
        { t: 7.0, db: -6 },
        { t: 7.5, db: -24 }
      ],
      lanes: [
        {
          label: "Titles",
          primary: false,
          clips: [
            { start: 3.0, end: 3.8, text: "DROP", role: "title", op: "generator.flash (4f)", delay: 360 },
            { start: 5.5, end: 6.25, text: "CLEAN", role: "title", op: "title.add", delay: 520 }
          ]
        },
        {
          label: "Video",
          primary: true,
          clips: [
            { start: 0.0, end: 1.5, text: "street.mov", sub: "2 beats", role: "video", op: "motion.beat_pulse 1.05x", delay: 40 },
            { start: 1.5, end: 3.0, text: "stairs.mov", sub: "2 beats", role: "video", op: "motion.beat_pulse 1.05x", delay: 110 },
            { start: 3.0, end: 4.5, text: "kickflip.mov", sub: "0.35x", role: "video", op: "speed.velocity 0.35x", speedCurve: true, delay: 190 },
            { start: 4.5, end: 6.0, text: "rail.mov", sub: "0.35x", role: "video", op: "speed.velocity 0.35x", speedCurve: true, delay: 270 },
            { start: 6.0, end: 7.5, text: "outro.mov", sub: "whip", role: "video", op: "motion.whip_pan", delay: 340 }
          ]
        },
        {
          label: "Beats",
          primary: false,
          isVoice: true,
          clips: [
            { start: 0.0, end: 3.0, text: "pre-drop · 2 beats/cut", role: "voice", op: "montage.beat", delay: 470 },
            { start: 3.0, end: 7.5, text: "drop · 1 beat/cut", role: "voice", op: "montage.beat", delay: 560 }
          ]
        },
        {
          label: "Music",
          primary: false,
          isMusic: true,
          clips: [
            { start: 0.0, end: 7.5, text: "night.mp3", sub: "-6 dB", role: "music", op: "audio.music_add", delay: 670 },
            { start: 3.0, end: 3.6, text: "drop", role: "sfx", op: "sfx.add", delay: 760 },
            { start: 6.0, end: 6.65, text: "whoosh", role: "sfx", op: "sfx.add", delay: 820 }
          ]
        }
      ]
    }
  };

  var state = {
    presetId: "tokyo",
    time: 0,
    playing: !reducedMotion,
    dragging: false,
    lastTs: null,
    rafId: null,
    timers: []
  };

  var tlEl = document.getElementById("timeline");
  var tlLabels = document.getElementById("tl-labels");
  var tlBody = document.getElementById("tl-body");
  var tlRuler = document.getElementById("tl-ruler");
  var tlLanes = document.getElementById("tl-lanes");
  var playhead = document.getElementById("playhead");
  var timecodeEl = document.getElementById("timecode");
  var opLiveEl = document.getElementById("op-live");
  var promptTextEl = document.getElementById("prompt-text");
  var promptMetaEl = document.getElementById("prompt-meta");
  var btnPlay = document.getElementById("btn-play");
  var btnReplay = document.getElementById("btn-replay");

  function pad2(n) {
    return n < 10 ? "0" + n : String(n);
  }

  function formatTC(seconds, fps) {
    var safe = Number.isFinite(seconds) && seconds > 0 ? seconds : 0;
    var nom = Math.max(1, Math.round(fps || 30));
    var framesTotal = Math.floor(safe * nom + 1e-6);
    var f = framesTotal % nom;
    var secsTotal = Math.floor(framesTotal / nom);
    var s = secsTotal % 60;
    var m = Math.floor(secsTotal / 60) % 60;
    var h = Math.floor(secsTotal / 3600);
    return pad2(h) + ":" + pad2(m) + ":" + pad2(s) + ":" + pad2(f);
  }

  function clearTimers() {
    while (state.timers.length) {
      window.clearTimeout(state.timers.pop());
    }
  }

  function currentPreset() {
    return PRESETS[state.presetId];
  }

  function updatePlayButton() {
    btnPlay.textContent = state.playing ? "Pause" : "Play";
    btnPlay.setAttribute("aria-label", state.playing ? "Pause playback" : "Play timeline");
  }

  function buildWaveformSvg(bars) {
    var ns = "http://www.w3.org/2000/svg";
    var svg = document.createElementNS(ns, "svg");
    svg.setAttribute("viewBox", "0 0 1000 44");
    svg.setAttribute("preserveAspectRatio", "none");
    svg.className.baseVal = "tl-svg";
    var step = 1000 / bars.length;
    for (var i = 0; i < bars.length; i++) {
      var h = Math.max(3, bars[i] * 28);
      var rect = document.createElementNS(ns, "rect");
      rect.setAttribute("x", (i * step + 1.5).toFixed(1));
      rect.setAttribute("y", ((44 - h) / 2).toFixed(1));
      rect.setAttribute("width", Math.max(2, step - 3).toFixed(1));
      rect.setAttribute("height", h.toFixed(1));
      rect.setAttribute("fill", "rgba(182, 240, 212, 0.24)");
      svg.appendChild(rect);
    }
    return svg;
  }

  function buildDuckSvg(curve, duration) {
    var ns = "http://www.w3.org/2000/svg";
    var svg = document.createElementNS(ns, "svg");
    svg.setAttribute("viewBox", "0 0 1000 44");
    svg.setAttribute("preserveAspectRatio", "none");
    svg.className.baseVal = "tl-svg";
    var pts = curve.map(function (pt) {
      var x = (pt.t / duration) * 1000;
      var norm = Math.max(0, Math.min(1, (pt.db + 60) / 56));
      var y = 39 - norm * 16;
      return x.toFixed(1) + "," + y.toFixed(1);
    });
    var poly = document.createElementNS(ns, "polyline");
    poly.setAttribute("points", pts.join(" "));
    poly.setAttribute("fill", "none");
    poly.setAttribute("stroke", "#D7F097");
    poly.setAttribute("stroke-width", "1.6");
    poly.setAttribute("vector-effect", "non-scaling-stroke");
    poly.className.baseVal = "tl-duck-path";
    svg.appendChild(poly);
    return { svg: svg, path: poly };
  }

  function buildSpeedCurveSvg() {
    var ns = "http://www.w3.org/2000/svg";
    var svg = document.createElementNS(ns, "svg");
    svg.setAttribute("viewBox", "0 0 100 48");
    svg.setAttribute("preserveAspectRatio", "none");
    svg.className.baseVal = "tl-svg";
    var path = document.createElementNS(ns, "path");
    path.setAttribute("d", "M 0 10 L 26 10 C 33 10 35 38 44 38 L 100 38");
    path.setAttribute("fill", "none");
    path.setAttribute("stroke", "rgba(242, 244, 248, 0.38)");
    path.setAttribute("stroke-width", "1.4");
    path.setAttribute("vector-effect", "non-scaling-stroke");
    svg.appendChild(path);
    return svg;
  }

  function updatePlayheadUI() {
    var p = currentPreset();
    var w = tlBody.clientWidth || 1;
    var frac = Math.max(0, Math.min(1, state.time / p.duration));
    var px = Math.min(Math.max(0, w - 1), frac * w);
    playhead.style.transform = "translateX(" + px.toFixed(2) + "px)";
    timecodeEl.textContent = formatTC(state.time, p.fps);
    tlEl.setAttribute("aria-valuenow", state.time.toFixed(2));

    var activeOp = "";
    var clips = tlLanes.querySelectorAll(".tl-clip");
    for (var i = 0; i < clips.length; i++) {
      var el = clips[i];
      var s = parseFloat(el.dataset.start);
      var e = parseFloat(el.dataset.end);
      var hit = state.time >= s && (state.time < e || (e >= p.duration && state.time <= e));
      el.classList.toggle("is-playing", hit);
      if (hit && el.dataset.primary === "1") {
        activeOp = el.dataset.op || activeOp;
      }
    }
    if (activeOp) {
      opLiveEl.textContent = activeOp;
    }
  }

  function finishBuild() {
    clearTimers();
    promptTextEl.textContent = currentPreset().prompt;
    tlLanes.querySelectorAll(".tl-clip:not(.is-placed)").forEach(function (c) {
      c.classList.add("is-placed");
    });
    tlLanes.querySelectorAll(".tl-duck-path:not(.is-drawn)").forEach(function (dp) {
      dp.classList.add("is-drawn");
    });
  }

  function renderPreset(id, animateBuild) {
    clearTimers();
    state.presetId = id;
    var p = currentPreset();
    state.time = reducedMotion ? p.pausedAt : 0;
    state.lastTs = null;

    document.querySelectorAll(".preset-tab").forEach(function (tab) {
      var on = tab.dataset.preset === id;
      tab.classList.toggle("is-active", on);
      tab.setAttribute("aria-selected", on ? "true" : "false");
    });

    promptMetaEl.textContent = p.meta;
    tlEl.setAttribute("aria-valuemax", String(p.duration));

    // Clean prompt reveal
    if (reducedMotion || !animateBuild) {
      promptTextEl.textContent = p.prompt;
    } else {
      promptTextEl.textContent = "";
      var full = p.prompt;
      var idx = 0;
      var stepChars = 3;
      (function typeNext() {
        idx = Math.min(full.length, idx + stepChars);
        promptTextEl.textContent = full.slice(0, idx);
        if (idx < full.length) {
          state.timers.push(window.setTimeout(typeNext, 16));
        }
      })();
    }

    tlLabels.innerHTML = "";
    tlRuler.innerHTML = "";
    tlLanes.innerHTML = "";

    var maxSec = Math.floor(p.duration);
    for (var s = 0; s <= maxSec; s++) {
      var tick = document.createElement("div");
      tick.className = "ruler-tick";
      tick.style.left = ((s / p.duration) * 100) + "%";
      tick.textContent = "00:0" + s;
      tlRuler.appendChild(tick);
    }

    if (p.beatTicks) {
      p.beatTicks.forEach(function (bt) {
        var b = document.createElement("div");
        b.className = "ruler-beat" + (Math.abs(bt - 3.0) < 0.01 ? " is-drop" : "");
        b.style.left = ((bt / p.duration) * 100) + "%";
        tlRuler.appendChild(b);
      });
    }

    var duckPaths = [];
    var bladeFlashes = [];
    var clipNodes = [];

    p.lanes.forEach(function (lane) {
      var lbl = document.createElement("div");
      lbl.className = "tl-label " + (lane.primary ? "is-primary" : "is-standard");
      lbl.textContent = lane.label;
      tlLabels.appendChild(lbl);

      var row = document.createElement("div");
      row.className = "tl-lane " + (lane.primary ? "is-primary" : "is-standard");

      if (lane.isVoice && p.waveform) {
        row.appendChild(buildWaveformSvg(p.waveform));
      }
      if (lane.isMusic && p.musicCurve) {
        var d = buildDuckSvg(p.musicCurve, p.duration);
        row.appendChild(d.svg);
        duckPaths.push(d.path);
      }

      if (lane.primary && p.cuts) {
        p.cuts.forEach(function (ct, ci) {
          var fl = document.createElement("div");
          fl.className = "tl-blade-flash";
          fl.style.left = ((ct / p.duration) * 100) + "%";
          row.appendChild(fl);
          bladeFlashes.push({ el: fl, delay: 240 + ci * 75 });
        });
      }

      lane.clips.forEach(function (clip) {
        var el = document.createElement("div");
        el.className = "tl-clip role-" + clip.role;
        el.dataset.start = String(clip.start);
        el.dataset.end = String(clip.end);
        el.dataset.op = clip.op || "";
        el.dataset.primary = lane.primary ? "1" : "0";
        el.style.left = ((clip.start / p.duration) * 100) + "%";
        el.style.width = "calc(" + (((clip.end - clip.start) / p.duration) * 100) + "% - 2px)";

        var text = document.createElement("span");
        text.className = "tl-clip-text";
        text.textContent = clip.text;
        el.appendChild(text);

        if (clip.sub) {
          var sub = document.createElement("span");
          sub.className = "tl-clip-sub";
          sub.textContent = clip.sub;
          el.appendChild(sub);
        }

        if (clip.speedCurve) {
          el.appendChild(buildSpeedCurveSvg());
        }
        if (typeof clip.keyAt === "number") {
          var notch = document.createElement("span");
          notch.className = "tl-key-notch";
          var rel = ((clip.keyAt - clip.start) / (clip.end - clip.start)) * 100;
          notch.style.left = Math.max(8, Math.min(92, rel)) + "%";
          el.appendChild(notch);
        }

        row.appendChild(el);
        clipNodes.push({ el: el, delay: clip.delay || 0 });
      });

      tlLanes.appendChild(row);
    });

    if (reducedMotion || !animateBuild) {
      clipNodes.forEach(function (c) { c.el.classList.add("is-placed"); });
      duckPaths.forEach(function (dp) { dp.classList.add("is-drawn"); });
    } else {
      clipNodes.forEach(function (c) {
        state.timers.push(window.setTimeout(function () {
          c.el.classList.add("is-placed");
        }, c.delay));
      });
      bladeFlashes.forEach(function (bf) {
        state.timers.push(window.setTimeout(function () {
          bf.el.classList.add("is-cut");
        }, bf.delay));
      });
      duckPaths.forEach(function (dp) {
        state.timers.push(window.setTimeout(function () {
          dp.classList.add("is-drawn");
        }, 720));
      });
    }

    updatePlayheadUI();
  }

  function scrubFromX(clientX) {
    var rect = tlBody.getBoundingClientRect();
    if (!rect.width) return;
    var frac = Math.max(0, Math.min(1, (clientX - rect.left) / rect.width));
    state.time = frac * currentPreset().duration;
    finishBuild();
    updatePlayheadUI();
  }

  function ensureLoop() {
    if (state.playing && !state.dragging && state.rafId === null) {
      state.lastTs = null;
      state.rafId = window.requestAnimationFrame(tick);
    }
  }

  tlEl.addEventListener("pointerdown", function (ev) {
    if (ev.button !== 0) return;
    state.dragging = true;
    state.playing = false;
    updatePlayButton();
    if (tlEl.setPointerCapture) {
      try { tlEl.setPointerCapture(ev.pointerId); } catch (_) {}
    }
    scrubFromX(ev.clientX);
  });

  tlEl.addEventListener("pointermove", function (ev) {
    if (!state.dragging) return;
    scrubFromX(ev.clientX);
  });

  function endDrag(ev) {
    if (!state.dragging) return;
    state.dragging = false;
    if (ev && tlEl.releasePointerCapture) {
      try { tlEl.releasePointerCapture(ev.pointerId); } catch (_) {}
    }
  }
  tlEl.addEventListener("pointerup", endDrag);
  tlEl.addEventListener("pointercancel", endDrag);
  tlEl.addEventListener("lostpointercapture", endDrag);

  tlEl.addEventListener("keydown", function (ev) {
    var step = ev.shiftKey ? 0.5 : 0.1;
    if (ev.key === "ArrowRight") {
      ev.preventDefault();
      state.playing = false;
      updatePlayButton();
      finishBuild();
      state.time = Math.min(currentPreset().duration, state.time + step);
      updatePlayheadUI();
    } else if (ev.key === "ArrowLeft") {
      ev.preventDefault();
      state.playing = false;
      updatePlayButton();
      finishBuild();
      state.time = Math.max(0, state.time - step);
      updatePlayheadUI();
    } else if (ev.code === "Space") {
      ev.preventDefault();
      state.playing = !state.playing;
      updatePlayButton();
      ensureLoop();
    }
  });

  document.querySelectorAll(".preset-tab").forEach(function (tab) {
    tab.addEventListener("click", function () {
      renderPreset(tab.dataset.preset, true);
      if (reducedMotion) {
        state.playing = false;
      } else {
        state.playing = true;
      }
      updatePlayButton();
      ensureLoop();
    });
  });

  btnPlay.addEventListener("click", function () {
    state.playing = !state.playing;
    updatePlayButton();
    ensureLoop();
  });

  btnReplay.addEventListener("click", function () {
    renderPreset(state.presetId, true);
    state.time = 0;
    updatePlayheadUI();
    if (!reducedMotion) {
      state.playing = true;
      updatePlayButton();
      ensureLoop();
    }
  });

  function tick(ts) {
    state.rafId = null;
    if (!state.playing || state.dragging) {
      state.lastTs = null;
      return;
    }
    if (state.lastTs !== null) {
      var dt = Math.min(0.1, (ts - state.lastTs) / 1000);
      state.time = (state.time + dt) % currentPreset().duration;
    }
    state.lastTs = ts;
    updatePlayheadUI();
    state.rafId = window.requestAnimationFrame(tick);
  }

  window.addEventListener("resize", updatePlayheadUI);

  // Demo video chapter seeking (queues seek cleanly if metadata isn't ready yet)
  var demoVideo = document.getElementById("demo-video");
  var chapterBtns = Array.prototype.slice.call(document.querySelectorAll(".chapter-btn"));
  var pendingSeek = null;

  function highlightChapter(t) {
    var active = 0;
    for (var i = 0; i < chapterBtns.length; i++) {
      if (t >= parseFloat(chapterBtns[i].dataset.seek) - 0.15) active = i;
    }
    chapterBtns.forEach(function (btn, idx) {
      btn.classList.toggle("is-active", idx === active);
    });
  }

  function applyVideoSeek(target) {
    if (!demoVideo) return;
    if (demoVideo.readyState >= 1) {
      demoVideo.currentTime = target;
      highlightChapter(target);
      var p = demoVideo.play();
      if (p && typeof p.catch === "function") p.catch(function () {});
    } else {
      pendingSeek = target;
      demoVideo.load();
    }
  }

  if (demoVideo) {
    demoVideo.addEventListener("loadedmetadata", function () {
      if (pendingSeek !== null) {
        var target = pendingSeek;
        pendingSeek = null;
        applyVideoSeek(target);
      }
    });
    demoVideo.addEventListener("timeupdate", function () {
      highlightChapter(demoVideo.currentTime || 0);
    });
  }

  chapterBtns.forEach(function (btn) {
    btn.addEventListener("click", function () {
      applyVideoSeek(parseFloat(btn.dataset.seek));
    });
  });

  // Contact sheet dialog
  var dialog = document.getElementById("preview-dialog");
  var openBtn = document.getElementById("open-preview");
  var closeBtn = document.getElementById("close-preview");
  if (openBtn && dialog) {
    openBtn.addEventListener("click", function () {
      if (typeof dialog.showModal === "function") dialog.showModal();
    });
  }
  if (closeBtn && dialog) {
    closeBtn.addEventListener("click", function () { dialog.close(); });
  }
  if (dialog) {
    dialog.addEventListener("click", function (ev) {
      if (ev.target === dialog) dialog.close();
    });
  }

  // Install tabs
  var agentTabs = document.querySelectorAll(".agent-tab");
  var agentPanels = document.querySelectorAll(".agent-panel");
  agentTabs.forEach(function (tab) {
    tab.addEventListener("click", function () {
      var target = tab.dataset.agent;
      agentTabs.forEach(function (t) {
        var on = t.dataset.agent === target;
        t.classList.toggle("is-active", on);
        t.setAttribute("aria-selected", on ? "true" : "false");
      });
      agentPanels.forEach(function (panel) {
        panel.hidden = panel.dataset.agentPanel !== target;
      });
    });
  });

  // Clipboard helper
  function copyText(text, done) {
    if (navigator.clipboard && navigator.clipboard.writeText) {
      navigator.clipboard.writeText(text).then(done, function () { fallbackCopy(text, done); });
    } else {
      fallbackCopy(text, done);
    }
  }

  function fallbackCopy(text, done) {
    var ta = document.createElement("textarea");
    ta.value = text;
    ta.style.position = "fixed";
    ta.style.opacity = "0";
    document.body.appendChild(ta);
    ta.focus();
    ta.select();
    try { document.execCommand("copy"); } catch (_) {}
    document.body.removeChild(ta);
    done();
  }

  document.querySelectorAll(".copy-btn").forEach(function (btn) {
    btn.addEventListener("click", function () {
      copyText(btn.dataset.copy || "", function () {
        if (btn._copyTimer) window.clearTimeout(btn._copyTimer);
        btn.textContent = "Copied";
        btn.classList.add("is-copied");
        btn._copyTimer = window.setTimeout(function () {
          btn.textContent = "Copy";
          btn.classList.remove("is-copied");
          btn._copyTimer = null;
        }, 1400);
      });
    });
  });

  updatePlayButton();
  renderPreset(state.presetId, true);
  ensureLoop();
})();

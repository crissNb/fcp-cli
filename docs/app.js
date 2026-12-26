(function () {
  var reducedMotion = window.matchMedia && window.matchMedia("(prefers-reduced-motion: reduce)").matches;
  var DURATION = 9.0;
  var FPS = 30;

  var SEGMENTS = [
    { start: 0.0, end: 2.2, label: "story build", tag: "DTD valid", role: "cli", cmd: "fcp-cli story build video.fcpxml storyboard.json" },
    { start: 2.2, end: 4.0, label: "01 · zoom punch", tag: "1.45x", role: "video", cmd: "fcp-cli motion zoom-punch video.fcpxml @0 --peak 1.45" },
    { start: 4.0, end: 5.7, label: "02 · beat cuts", tag: "1.2x", role: "video", cmd: "fcp-cli speed set video.fcpxml @1 1.2" },
    { start: 5.7, end: 7.4, label: "03 · storyboard", tag: "xml", role: "video", cmd: 'fcp-cli title add video.fcpxml "STORYBOARD" --at 5.7s' },
    { start: 7.4, end: 9.0, label: "fcp import", tag: "FCP", role: "import", cmd: "fcp-cli fcp import video.fcpxml" }
  ];

  var TITLES = [
    { start: 2.25, end: 3.9, label: "ZOOM PUNCH" },
    { start: 4.05, end: 5.65, label: "BEAT CUTS" },
    { start: 5.75, end: 7.35, label: "STORYBOARD" }
  ];

  var heroVideo = document.getElementById("hero-video");
  var studioSheet = document.getElementById("studio-sheet");
  var liveCmdBtn = document.getElementById("live-cmd");
  var liveCmdText = document.getElementById("live-cmd-text");
  var studioTc = document.getElementById("studio-tc");
  var btnPlay = document.getElementById("btn-play");
  var btnSound = document.getElementById("btn-sound");
  var btnSheet = document.getElementById("btn-sheet");
  var btnBackVideo = document.getElementById("btn-back-video");
  var tlEl = document.getElementById("timeline");
  var tlBody = document.getElementById("tl-body");
  var tlRuler = document.getElementById("tl-ruler");
  var tlLanes = document.getElementById("tl-lanes");
  var playhead = document.getElementById("playhead");

  var state = {
    dragging: false,
    wasPlayingBeforeDrag: false,
    wasPlayingBeforeSheet: false,
    sheetOpen: false,
    pendingSeek: null,
    metadataInitialized: false,
    rafId: null,
    activeCmd: SEGMENTS[0].cmd,
    cmdCopied: false
  };

  function pad2(n) {
    return n < 10 ? "0" + n : String(n);
  }

  function formatTC(seconds) {
    var safe = Number.isFinite(seconds) && seconds > 0 ? seconds : 0;
    var totalFrames = Math.floor(safe * FPS + 1e-6);
    var f = totalFrames % FPS;
    var totalSec = Math.floor(totalFrames / FPS);
    var s = totalSec % 60;
    var m = Math.floor(totalSec / 60) % 60;
    return "00:" + pad2(m) + ":" + pad2(s) + ":" + pad2(f);
  }

  function videoDuration() {
    return heroVideo && Number.isFinite(heroVideo.duration) && heroVideo.duration > 0
      ? heroVideo.duration
      : DURATION;
  }

  function buildWaveformSvg(count) {
    var ns = "http://www.w3.org/2000/svg";
    var svg = document.createElementNS(ns, "svg");
    svg.setAttribute("viewBox", "0 0 1000 30");
    svg.setAttribute("preserveAspectRatio", "none");
    svg.className.baseVal = "tl-wave";
    var step = 1000 / count;
    var s = 42;
    for (var i = 0; i < count; i++) {
      s = (s * 1664525 + 1013904223) >>> 0;
      var frac = i / count;
      var quiet = frac < 0.22 || frac > 0.85;
      var amp = quiet ? 0.1 : 0.28 + 0.65 * Math.abs(Math.sin(i * 0.48)) * (0.5 + 0.5 * ((s % 1000) / 1000));
      var h = Math.max(2, amp * 20);
      var rect = document.createElementNS(ns, "rect");
      rect.setAttribute("x", (i * step + 1.5).toFixed(1));
      rect.setAttribute("y", ((30 - h) / 2).toFixed(1));
      rect.setAttribute("width", Math.max(2, step - 3).toFixed(1));
      rect.setAttribute("height", h.toFixed(1));
      rect.setAttribute("fill", "rgba(142, 149, 163, 0.2)");
      svg.appendChild(rect);
    }
    return svg;
  }

  function buildTimeline() {
    tlRuler.innerHTML = "";
    tlLanes.innerHTML = "";

    for (var sec = 0; sec <= 8; sec++) {
      var tick = document.createElement("div");
      tick.className = "ruler-tick";
      tick.style.left = ((sec / DURATION) * 100) + "%";
      tick.textContent = "00:0" + sec;
      tlRuler.appendChild(tick);
    }

    // Track 1: main synced segments matching demo.mp4
    var mainLane = document.createElement("div");
    mainLane.className = "tl-lane is-main";
    SEGMENTS.forEach(function (seg) {
      var el = document.createElement("div");
      el.className = "tl-clip role-" + seg.role;
      el.dataset.start = String(seg.start);
      el.dataset.end = String(seg.end);
      el.dataset.cmd = seg.cmd;
      el.style.left = ((seg.start / DURATION) * 100) + "%";
      el.style.width = "calc(" + (((seg.end - seg.start) / DURATION) * 100) + "% - 2px)";

      var text = document.createElement("span");
      text.className = "tl-clip-text";
      text.textContent = seg.label;
      el.appendChild(text);

      if (seg.tag) {
        var tag = document.createElement("span");
        tag.className = "tl-clip-tag";
        tag.textContent = seg.tag;
        el.appendChild(tag);
      }
      mainLane.appendChild(el);
    });
    tlLanes.appendChild(mainLane);

    // Track 2: captions & audio cue track
    var subLane = document.createElement("div");
    subLane.className = "tl-lane is-sub";
    subLane.appendChild(buildWaveformSvg(90));
    TITLES.forEach(function (item) {
      var el = document.createElement("div");
      el.className = "tl-clip role-title";
      el.dataset.start = String(item.start);
      el.dataset.end = String(item.end);
      el.style.left = ((item.start / DURATION) * 100) + "%";
      el.style.width = "calc(" + (((item.end - item.start) / DURATION) * 100) + "% - 2px)";
      var text = document.createElement("span");
      text.className = "tl-clip-text";
      text.textContent = item.label;
      el.appendChild(text);
      subLane.appendChild(el);
    });
    tlLanes.appendChild(subLane);
  }

  function syncUI(timeOverride) {
    var dur = videoDuration();
    var t = typeof timeOverride === "number" ? timeOverride : (heroVideo ? heroVideo.currentTime || 0 : 0);
    t = Math.max(0, Math.min(dur, t));

    var w = tlBody.clientWidth || 1;
    var frac = dur > 0 ? t / dur : 0;
    var px = Math.min(Math.max(0, w - 1), frac * w);
    playhead.style.transform = "translateX(" + px.toFixed(2) + "px)";
    studioTc.textContent = formatTC(t);
    tlEl.setAttribute("aria-valuenow", t.toFixed(2));
    tlEl.setAttribute("aria-valuemax", dur.toFixed(1));

    var clips = tlLanes.querySelectorAll(".tl-clip");
    var foundCmd = null;
    for (var i = 0; i < clips.length; i++) {
      var el = clips[i];
      var s = parseFloat(el.dataset.start);
      var e = parseFloat(el.dataset.end);
      var hit = t >= s && (t < e || (e >= DURATION && t <= dur));
      el.classList.toggle("is-active", hit);
      if (hit && el.dataset.cmd) {
        foundCmd = el.dataset.cmd;
      }
    }

    if (foundCmd && foundCmd !== state.activeCmd) {
      state.activeCmd = foundCmd;
      if (!state.cmdCopied) {
        liveCmdText.textContent = foundCmd;
      }
    }
  }

  function updateButtons() {
    var playing = heroVideo && !heroVideo.paused && !heroVideo.ended;
    btnPlay.textContent = playing ? "Pause" : "Play";
    btnPlay.setAttribute("aria-label", playing ? "Pause video" : "Play video");

    var unmuted = heroVideo && !heroVideo.muted;
    btnSound.textContent = unmuted ? "Sound on" : "Sound off";
    btnSound.classList.toggle("is-on", unmuted);
    btnSound.setAttribute("aria-label", unmuted ? "Mute video" : "Unmute video");

    btnSheet.classList.toggle("is-on", state.sheetOpen);
    btnSheet.setAttribute("aria-pressed", state.sheetOpen ? "true" : "false");
  }

  function safePlay() {
    if (!heroVideo) return;
    var p = heroVideo.play();
    if (p && typeof p.catch === "function") {
      p.catch(updateButtons);
    }
  }

  function setSheetOpen(open) {
    if (open === state.sheetOpen) return;
    state.sheetOpen = open;
    studioSheet.hidden = !open;
    if (open) {
      state.wasPlayingBeforeSheet = Boolean(heroVideo && !heroVideo.paused);
      if (heroVideo && !heroVideo.paused) heroVideo.pause();
    } else if (state.wasPlayingBeforeSheet) {
      safePlay();
    }
    updateButtons();
  }

  function ensureLoop() {
    if (heroVideo && !heroVideo.paused && !state.dragging && state.rafId === null) {
      state.rafId = window.requestAnimationFrame(tick);
    }
  }

  function tick() {
    state.rafId = null;
    if (!heroVideo || heroVideo.paused || state.dragging) {
      return;
    }
    syncUI();
    state.rafId = window.requestAnimationFrame(tick);
  }

  function seekTo(seconds) {
    if (!heroVideo) return;
    var dur = videoDuration();
    var target = Math.max(0, Math.min(dur, seconds));
    if (state.sheetOpen) {
      state.wasPlayingBeforeSheet = false;
      setSheetOpen(false);
    }
    if (heroVideo.readyState >= 1) {
      heroVideo.currentTime = target;
      state.pendingSeek = null;
    } else {
      state.pendingSeek = target;
    }
    syncUI(target);
  }

  function scrubFromX(clientX) {
    var rect = tlBody.getBoundingClientRect();
    if (!rect.width) return;
    var frac = Math.max(0, Math.min(1, (clientX - rect.left) / rect.width));
    seekTo(frac * videoDuration());
  }

  tlEl.addEventListener("pointerdown", function (ev) {
    if (ev.button !== 0) return;
    state.dragging = true;
    state.wasPlayingBeforeDrag = Boolean(heroVideo && !heroVideo.paused);
    if (heroVideo && !heroVideo.paused) heroVideo.pause();
    if (tlEl.setPointerCapture) {
      try { tlEl.setPointerCapture(ev.pointerId); } catch (_) {}
    }
    scrubFromX(ev.clientX);
    updateButtons();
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
    if (state.wasPlayingBeforeDrag && heroVideo) {
      safePlay();
    }
    updateButtons();
    ensureLoop();
  }

  tlEl.addEventListener("pointerup", endDrag);
  tlEl.addEventListener("pointercancel", endDrag);
  tlEl.addEventListener("lostpointercapture", endDrag);

  tlEl.addEventListener("keydown", function (ev) {
    var step = ev.shiftKey ? 0.5 : 0.15;
    if (ev.key === "ArrowRight") {
      ev.preventDefault();
      if (heroVideo) heroVideo.pause();
      seekTo((heroVideo ? heroVideo.currentTime : 0) + step);
      updateButtons();
    } else if (ev.key === "ArrowLeft") {
      ev.preventDefault();
      if (heroVideo) heroVideo.pause();
      seekTo((heroVideo ? heroVideo.currentTime : 0) - step);
      updateButtons();
    } else if (ev.code === "Space") {
      ev.preventDefault();
      togglePlay();
    }
  });

  function togglePlay() {
    if (!heroVideo) return;
    if (state.sheetOpen) {
      state.wasPlayingBeforeSheet = false;
      setSheetOpen(false);
    }
    if (heroVideo.paused) {
      safePlay();
    } else {
      heroVideo.pause();
    }
    updateButtons();
    ensureLoop();
  }

  function onMetadataReady() {
    if (!heroVideo || state.metadataInitialized) return;
    state.metadataInitialized = true;
    if (state.pendingSeek !== null) {
      heroVideo.currentTime = state.pendingSeek;
      state.pendingSeek = null;
    } else if (reducedMotion) {
      heroVideo.pause();
      heroVideo.currentTime = 2.25;
    } else {
      safePlay();
    }
    syncUI();
    updateButtons();
    ensureLoop();
  }

  btnPlay.addEventListener("click", togglePlay);
  if (heroVideo) {
    heroVideo.addEventListener("click", togglePlay);
    heroVideo.addEventListener("play", function () { updateButtons(); ensureLoop(); });
    heroVideo.addEventListener("pause", function () { updateButtons(); if (!state.dragging) syncUI(); });
    heroVideo.addEventListener("timeupdate", function () { if (!state.dragging) syncUI(); });
    heroVideo.addEventListener("loadedmetadata", onMetadataReady);
  }

  btnSound.addEventListener("click", function () {
    if (!heroVideo) return;
    heroVideo.muted = !heroVideo.muted;
    if (!heroVideo.muted && heroVideo.paused && !state.sheetOpen) {
      safePlay();
    }
    updateButtons();
  });

  btnSheet.addEventListener("click", function () {
    setSheetOpen(!state.sheetOpen);
  });

  btnBackVideo.addEventListener("click", function () {
    setSheetOpen(false);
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

  liveCmdBtn.addEventListener("click", function () {
    copyText(state.activeCmd, function () {
      if (liveCmdBtn._copyTimer) window.clearTimeout(liveCmdBtn._copyTimer);
      state.cmdCopied = true;
      liveCmdText.textContent = "Copied: " + state.activeCmd;
      liveCmdBtn._copyTimer = window.setTimeout(function () {
        state.cmdCopied = false;
        liveCmdText.textContent = state.activeCmd;
        liveCmdBtn._copyTimer = null;
      }, 1300);
    });
  });

  function bindCopyButton(btn, restoreLabel) {
    btn.addEventListener("click", function () {
      copyText(btn.dataset.copy || "", function () {
        if (btn._copyTimer) window.clearTimeout(btn._copyTimer);
        btn.textContent = "Copied";
        btn.classList.add("is-copied");
        btn._copyTimer = window.setTimeout(function () {
          btn.textContent = restoreLabel;
          btn.classList.remove("is-copied");
          btn._copyTimer = null;
        }, 1400);
      });
    });
  }

  document.querySelectorAll(".copy-btn").forEach(function (b) { bindCopyButton(b, "Copy"); });
  document.querySelectorAll(".prereq-copy").forEach(function (b) { bindCopyButton(b, "Copy CLI setup"); });
  document.querySelectorAll(".prompt-copy").forEach(function (b) { bindCopyButton(b, "Copy prompt"); });

  // Hero install tabs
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

  window.addEventListener("resize", function () { syncUI(); });

  buildTimeline();
  syncUI(reducedMotion ? 2.25 : 0);
  updateButtons();
  if (heroVideo && heroVideo.readyState >= 1) {
    onMetadataReady();
  }
})();

(function () {
  "use strict";
  var root = document.documentElement;
  function save(key, value) { try { localStorage.setItem(key, value); } catch (e) {} }

  // Language: from ?lang=xx (or pt-BR), saved preference, or browser languages.
  var english = {}, lang = "en", initialUrlLang = false;
  document.querySelectorAll("[data-t]").forEach(function (el) {
    if (!(el.dataset.t in english)) english[el.dataset.t] = el.innerHTML;
  });
  function T(key) { return (TEXTS[lang] && TEXTS[lang][key]) || TEXTS.en[key] || english[key] || key; }
  function fmt(key) {
    var s = T(key), a = arguments;
    return s.replace(/\{(\d+)\}/g, function (_, n) { return a[+n + 1] != null ? a[+n + 1] : ""; });
  }
  (function () {
    var m = /[?&]lang=([a-zA-Z-]+)/.exec(location.search);
    var asked = m ? m[1].slice(0, 2).toLowerCase() : null;
    if (asked && TEXTS[asked]) initialUrlLang = true;
    var kept = null;
    try { kept = localStorage.getItem("stemwerk-lang"); } catch (e) {}
    var wish = [asked, kept].concat((navigator.languages || [navigator.language || "en"]).map(function (l) {
      return l.slice(0, 2).toLowerCase();
    }));
    for (var i = 0; i < wish.length; i++) if (wish[i] && TEXTS[wish[i]]) { lang = wish[i]; break; }
  })();

  // The demo: length of the loop and the waveforms are in demo.js, the sound is in assets/audio.
  var BINS = DEMO.bins, LOOP_SEC = DEMO.seconds, W64 = DEMO.waves;
  var W = {};
  Object.keys(W64).forEach(function (k) {
    var bin = atob(W64[k]), a = new Float32Array(bin.length);
    for (var i = 0; i < bin.length; i++) a[i] = bin.charCodeAt(i) / 255;
    W[k] = a;
  });

  var kitDefs = [
    ["t_kick", "#e67846", "kit-kick"],
    ["t_snare", "#f0be50", "kit-snare"],
    ["t_toms", "#78c878", "kit-toms"],
    ["t_hat", "#5abee6", "kit-hat"],
    ["t_ride", "#9682f0", "kit-ride"],
    ["t_crash", "#f078b4", "kit-crash"]
  ];
  var flows = {
    stem: [
      ["t_song", "#a9b3b1", "song"],
      ["t_vocals", "#ff6464", "s4-vocals"],
      ["t_drums", "#64c8ff", "s4-drums"],
      ["t_bass", "#9664ff", "s4-bass"],
      ["t_other", "#64ff96", "s4-other"]
    ],
    stem6: [
      ["t_song", "#a9b3b1", "song"],
      ["t_vocals", "#ff6464", "s6-vocals"],
      ["t_drums", "#64c8ff", "s6-drums"],
      ["t_bass", "#9664ff", "s6-bass"],
      ["t_other", "#64ff96", "s6-other"],
      ["t_guitar", "#ffb450", "s6-guitar"],
      ["t_piano", "#ff78c8", "s6-piano"]
    ],
    kit: [["t_song", "#a9b3b1", "song"]].concat(kitDefs),
    direct: [["t_drumtrack", "#a9b3b1", "s4-drums"]].concat(kitDefs),
    hq: [
      ["t_song", "#a9b3b1", "song"],
      ["t_vocals", "#ff6464", "hq-vocals"],
      ["t_instr", "#64ff96", "hq-instr"]
    ],
    dereverb: [
      ["t_song", "#a9b3b1", "song"],
      ["t_dry", "#ffcd5a", "dr-dry"],
      ["t_reverb", "#78aaff", "dr-reverb"],
      ["t_instr", "#64ff96", "hq-instr"]
    ]
  };

  var view = document.getElementById("view"), lanes, playhead, rows = [], current = "stem", six = false, run = 0;
  var still = window.matchMedia("(prefers-reduced-motion: reduce)");
  var ruler = document.createElement("div");
  ruler.className = "ruler";
  for (var b = 1; b <= 8; b++) {
    var n = document.createElement("span");
    n.textContent = b;
    ruler.appendChild(n);
  }
  lanes = document.createElement("div");
  lanes.className = "lanes";
  playhead = document.createElement("div");
  playhead.className = "playhead";
  view.appendChild(ruler);
  view.appendChild(lanes);
  view.appendChild(playhead);

  // Web Audio M/S deck: 0 KB loaded until the visitor clicks Listen or Solo.
  var ctx = null, buffers = {}, inflight = {};
  var playing = false, loadingAudio = false, playEpoch = 0;
  var startCtxTime = 0, startOffset = 0, loopDur = LOOP_SEC, rafId = 0;
  var playBtn = document.getElementById("play"), playLbl = document.getElementById("play-label");
  var resetBtn = document.getElementById("reset-ms"), posEl = document.getElementById("pos"), outLine = document.getElementById("out-line");

  function activeFlowKey() { return current === "stem" && six ? "stem6" : current; }

  function getAudioOffset() {
    if (!playing || !ctx) return startOffset;
    return (startOffset + Math.max(0, ctx.currentTime - startCtxTime)) % loopDur;
  }

  function formatBarsBeats(sec) {
    var totalBeats = (sec / loopDur) * 32;
    var bar = Math.min(8, Math.floor(totalBeats / 4) + 1);
    var beat = Math.min(4, Math.floor(totalBeats % 4) + 1);
    var hund = Math.min(99, Math.floor((totalBeats % 1) * 100));
    return bar + "." + beat + "." + (hund < 10 ? "0" : "") + hund;
  }

  function updatePlayheadUI(sec) {
    var pct = Math.max(0, Math.min(1, sec / loopDur));
    var trackCanvas = rows[0] && rows[0].canvas;
    if (trackCanvas && trackCanvas.clientWidth > 0) {
      var headWidth = rows[0].lane.querySelector(".name").offsetWidth;
      playhead.style.left = (headWidth + pct * trackCanvas.clientWidth) + "px";
    }
    posEl.textContent = formatBarsBeats(sec);
  }

  function tickPlayhead() {
    if (!playing) return;
    updatePlayheadUI(getAudioOffset());
    rafId = requestAnimationFrame(tickPlayhead);
  }

  function isDefaultMS() {
    for (var i = 0; i < rows.length; i++) {
      if (rows[i].solo) return false;
      if (rows[i].mute !== (i === 0)) return false;
    }
    return true;
  }

  function updatePlayBtnText() {
    if (loadingAudio) {
      playLbl.textContent = T("loading");
      playBtn.disabled = true;
    } else {
      playBtn.disabled = false;
      playLbl.textContent = T(playing ? "stop" : "play");
      playBtn.setAttribute("aria-pressed", String(playing));
    }
  }

  // The first row is the source and the others add up to it. Both together would be twice as loud, so then each plays at half level.
  function levels(list) {
    var anySolo = list.some(function (r) { return r.solo; });
    var on = list.map(function (r) { return anySolo ? r.solo : !r.mute; });
    var level = on[0] && on.slice(1).some(Boolean) ? 0.5 : 1;
    return on.map(function (x) { return x ? level : 0; });
  }

  function applyGains() {
    var level = levels(rows);
    var anySolo = rows.some(function (r) { return r.solo; });
    var soloNames = [];
    rows.forEach(function (r, idx) {
      var audible = anySolo ? r.solo : !r.mute;
      r.lane.classList.toggle("is-silent", !audible);
      r.mBtn.setAttribute("aria-pressed", String(r.mute));
      r.sBtn.setAttribute("aria-pressed", String(r.solo));
      if (r.solo) soloNames.push(r.title);
      if (r.gain && ctx) {
        r.gain.gain.setTargetAtTime(level[idx], ctx.currentTime, 0.008);
      }
    });
    resetBtn.hidden = isDefaultMS();
    if (anySolo && rows[0] && rows[0].solo && soloNames.length === 1) {
      outLine.textContent = T("out_orig");
    } else if (anySolo) {
      outLine.textContent = fmt("out_solo", soloNames.join(", "));
    } else {
      outLine.textContent = fmt("out_line", rows.length - 1);
    }
  }

  function stopNodes() {
    if (fading) { fadeOut(fading, ctx.currentTime); fading = null; }
    rows.forEach(function (r) {
      if (r.srcNode) {
        try { r.srcNode.stop(); } catch (e) {}
        try { r.srcNode.disconnect(); } catch (e) {}
        r.srcNode = null;
      }
      if (r.gain) {
        try { r.gain.disconnect(); } catch (e) {}
        r.gain = null;
      }
    });
  }

  function loadBuffer(audioKey) {
    if (buffers[audioKey]) return Promise.resolve(buffers[audioKey]);
    if (inflight[audioKey]) return inflight[audioKey];
    inflight[audioKey] = fetch("assets/audio/" + audioKey + ".mp3")
      .then(function (res) {
        if (!res.ok) throw new Error("HTTP " + res.status);
        return res.arrayBuffer();
      })
      .then(function (ab) { return ctx.decodeAudioData(ab); })
      .then(function (buf) {
        buffers[audioKey] = buf;
        delete inflight[audioKey];
        return buf;
      })
      .catch(function (err) {
        delete inflight[audioKey];
        throw err;
      });
    return inflight[audioKey];
  }

  // Some browsers leave the encoder delay of an MP3 in the decoded sound. Then the loop starts a little later in the buffer.
  function loopStartOf(buf) { return buf.duration - LOOP_SEC > 0.02 ? 1105 / 44100 : 0; }

  // "carry" holds the nodes of the previous workflow. They play on until the new ones take over at the same place in the bar.
  function startPlaybackAt(offsetSec, carry) {
    if (!ctx) {
      var AC = window.AudioContext || window.webkitAudioContext;
      if (!AC) return;
      ctx = new AC();
    }
    if (ctx.state === "suspended") ctx.resume();
    var myEpoch = ++playEpoch;
    var targetRows = rows.slice();
    var keys = targetRows.map(function (r) { return r.audioKey; });
    if (keys.some(function (k) { return !buffers[k]; }) && !carry) {
      loadingAudio = true;
      updatePlayBtnText();
    }
    if (!carry) stopNodes();
    Promise.all(keys.map(loadBuffer)).then(function (decoded) {
      if (myEpoch !== playEpoch) return;
      loadingAudio = false;
      var when = ctx.currentTime + 0.03;
      var from = carry ? startOffset + (when - startCtxTime) : offsetSec;
      from = ((from % LOOP_SEC) + LOOP_SEC) % LOOP_SEC;
      var level = levels(targetRows);
      targetRows.forEach(function (r, i) {
        var g = ctx.createGain(), at = loopStartOf(decoded[i]);
        g.gain.setValueAtTime(0, when);
        g.gain.linearRampToValueAtTime(level[i], when + 0.012);
        g.connect(ctx.destination);
        var s = ctx.createBufferSource();
        s.buffer = decoded[i];
        s.loop = true;
        s.loopStart = at;
        s.loopEnd = at + LOOP_SEC;
        s.connect(g);
        s.start(when, at + from);
        r.gain = g;
        r.srcNode = s;
      });
      if (carry) fadeOut(carry, when);
      fading = null;
      startOffset = from;
      startCtxTime = when;
      playing = true;
      playhead.classList.add("on");
      updatePlayBtnText();
      applyGains();
      cancelAnimationFrame(rafId);
      rafId = requestAnimationFrame(tickPlayhead);
    }).catch(function () {
      if (myEpoch !== playEpoch) return;
      if (carry) fadeOut(carry, ctx.currentTime);
      fading = null;
      loadingAudio = false;
      playing = false;
      updatePlayBtnText();
      outLine.textContent = T("audio_err");
    });
  }

  var fading = null;
  function takeNodes() {
    var nodes = (fading || []).concat(rows.filter(function (r) { return r.srcNode; }).map(function (r) { return { src: r.srcNode, gain: r.gain }; }));
    rows.forEach(function (r) { r.srcNode = null; r.gain = null; });
    return nodes;
  }
  function fadeOut(nodes, when) {
    nodes.forEach(function (n) {
      try {
        n.gain.gain.cancelScheduledValues(when);
        n.gain.gain.setTargetAtTime(0, when, 0.004);
        n.src.stop(when + 0.05);
      } catch (e) {}
    });
  }

  function stopPlayback(resetPos) {
    playEpoch++;
    loadingAudio = false;
    if (playing) startOffset = resetPos ? 0 : getAudioOffset();
    else if (resetPos) startOffset = 0;
    playing = false;
    cancelAnimationFrame(rafId);
    stopNodes();
    if (resetPos) {
      playhead.classList.remove("on");
      posEl.textContent = "1.1.00";
    } else {
      updatePlayheadUI(startOffset);
    }
    updatePlayBtnText();
  }

  playBtn.addEventListener("click", function () {
    if (playing || loadingAudio) stopPlayback(false);
    else startPlaybackAt(startOffset);
  });

  resetBtn.addEventListener("click", function () {
    rows.forEach(function (r, idx) {
      r.mute = idx === 0;
      r.solo = false;
    });
    applyGains();
  });

  function seekFromClientX(clientX, rect) {
    if (!rect.width) return;
    var pct = Math.max(0, Math.min(0.999, (clientX - rect.left) / rect.width));
    var targetSec = pct * loopDur;
    startOffset = targetSec;
    playhead.classList.add("on");
    updatePlayheadUI(targetSec);
    if (playing) startPlaybackAt(targetSec);
    else startPlaybackAt(targetSec);
  }

  ruler.addEventListener("click", function (e) {
    seekFromClientX(e.clientX, ruler.getBoundingClientRect());
  });

  function paint(row, upTo) {
    var c = row.canvas, w = c.clientWidth, h = c.clientHeight, d = Math.min(2, window.devicePixelRatio || 1);
    if (!w || !h) return;
    if (c.width !== Math.round(w * d) || c.height !== Math.round(h * d)) {
      c.width = Math.round(w * d);
      c.height = Math.round(h * d);
    }
    var g = c.getContext("2d");
    g.setTransform(d, 0, 0, d, 0, 0);
    g.clearRect(0, 0, w, h);
    var end = w * upTo;
    if (end < 1) return;
    g.fillStyle = row.color;
    g.fillRect(0, 3, end, h - 6);
    g.fillStyle = "rgba(12,16,16,.86)";
    var mid = h / 2, top = (h - 12) / 2, data = row.data;
    for (var x = 0; x < end; x++) {
      var a = Math.floor(x / w * BINS), z = Math.max(a + 1, Math.floor((x + 1) / w * BINS)), v = 0;
      for (var i = a; i < z && i < BINS; i++) v = Math.max(v, data[i]);
      var grain = 0.8 + 0.2 * Math.abs(Math.sin(x * 12.9898) * 43758.5453 % 1);
      var s = Math.max(0.65, Math.min(1, v * 0.9) * grain * top);
      g.fillRect(x, mid - s, 1, 2 * s);
    }
  }

  function show(id, animate) {
    var wasPlaying = playing;
    var resumeAt = wasPlaying ? getAudioOffset() : startOffset;
    if (wasPlaying) fading = takeNodes();
    current = id;
    document.querySelectorAll("[data-wf]").forEach(function (el) { el.setAttribute("aria-pressed", String(el.dataset.wf === id)); });
    document.querySelectorAll("[data-says]").forEach(function (el) { el.classList.toggle("on", el.dataset.says === id); });
    document.getElementById("model").hidden = id !== "stem";
    document.querySelectorAll("[data-six]").forEach(function (el) { el.setAttribute("aria-pressed", String((el.dataset.six === "1") === six)); });
    lanes.textContent = "";

    rows = flows[activeFlowKey()].map(function (t, k) {
      var title = T(t[0]);
      var lane = document.createElement("div");
      var name = document.createElement("div");
      var no = document.createElement("b");
      var lbl = document.createElement("span");
      var ms = document.createElement("div");
      var mBtn = document.createElement("button");
      var sBtn = document.createElement("button");
      var c = document.createElement("canvas");

      lane.className = k === 0 ? "lane src" : "lane";
      lane.style.setProperty("--c", t[1]);
      name.className = "name";
      no.textContent = k + 1;
      lbl.className = "t-lbl";
      lbl.textContent = title;
      lbl.title = title;

      ms.className = "ms-btns";
      mBtn.type = "button";
      mBtn.className = "ms-btn m";
      mBtn.textContent = "M";
      mBtn.dataset.tip = "tip_m";
      mBtn.setAttribute("aria-label", fmt("mute_x", title));

      sBtn.type = "button";
      sBtn.className = "ms-btn s";
      sBtn.textContent = "S";
      sBtn.dataset.tip = "tip_s";
      sBtn.setAttribute("aria-label", fmt("solo_x", title));

      ms.appendChild(mBtn);
      ms.appendChild(sBtn);
      name.appendChild(no);
      name.appendChild(lbl);
      name.appendChild(ms);
      lane.appendChild(name);
      lane.appendChild(c);
      lanes.appendChild(lane);

      var row = {
        lane: lane,
        canvas: c,
        color: t[1],
        audioKey: t[2],
        data: W[t[2]],
        title: title,
        mute: k === 0,
        solo: false,
        mBtn: mBtn,
        sBtn: sBtn,
        gain: null,
        srcNode: null
      };

      mBtn.addEventListener("click", function () {
        row.mute = !row.mute;
        if (row.mute && row.solo) row.solo = false;
        applyGains();
      });
      sBtn.addEventListener("click", function () {
        row.solo = !row.solo;
        applyGains();
        if (row.solo && !playing && !loadingAudio) startPlaybackAt(startOffset);
      });
      c.addEventListener("click", function (e) {
        seekFromClientX(e.clientX, c.getBoundingClientRect());
      });
      return row;
    });

    applyGains();
    if (wasPlaying) startPlaybackAt(resumeAt, fading);
    else if (startOffset > 0) updatePlayheadUI(startOffset);

    var mine = ++run, t0 = null;
    if (!animate || still.matches) {
      rows.forEach(function (r) { paint(r, 1); });
      return;
    }
    paint(rows[0], 1);
    (function frame(t) {
      if (mine !== run) return;
      if (t0 === null && t) t0 = t;
      var p = t ? Math.min(1, (t - t0) / 550) : 0;
      for (var k = 1; k < rows.length; k++) paint(rows[k], p);
      if (p < 1) requestAnimationFrame(frame);
    })(0);
  }

  document.querySelectorAll("[data-wf]").forEach(function (el) {
    el.addEventListener("click", function () { show(el.dataset.wf, true); });
  });
  document.querySelectorAll("[data-six]").forEach(function (el) {
    el.addEventListener("click", function () { six = el.dataset.six === "1"; show("stem", true); });
  });
  var wait;
  window.addEventListener("resize", function () {
    clearTimeout(wait);
    wait = setTimeout(function () {
      run++;
      rows.forEach(function (r) { paint(r, 1); });
      if (playing || startOffset > 0) updatePlayheadUI(getAudioOffset());
    }, 80);
  });

  // Screenshots gallery + opposite-look preloading + native <dialog> lightbox
  var looks = { native: "REAPER Native", visual: "flarkAUDIO Visual" };
  var look = "visual", shot = "simple", img = document.getElementById("shot"), said = document.getElementById("shot-text");
  var setupImg = document.getElementById("setup-img");
  var preloaded = {};
  function IMG(name) { return "assets/" + name + ".webp"; }
  function preloadImg(src) {
    if (preloaded[src]) return;
    preloaded[src] = true;
    var p = new Image();
    p.src = src;
  }
  function currentShotKey() {
    return shot === "extra" ? (look === "native" ? "modes" : "gallery") : shot;
  }
  function shoot() {
    var s = currentShotKey();
    var src = IMG(look + "-" + shot);
    img.src = src;
    img.alt = fmt("alt_in", looks[look], T("alt_" + s));
    said.textContent = T("s_" + s);
    setupImg.alt = T("alt_setup");
    document.querySelectorAll("[data-look]").forEach(function (el) { el.setAttribute("aria-pressed", String(el.dataset.look === look)); });
    document.querySelectorAll("[data-shot]").forEach(function (el) {
      el.setAttribute("aria-pressed", String(el.dataset.shot === shot));
      if (el.dataset.shot === "extra") el.textContent = look === "native" ? "UI Modes" : "Gallery";
    });
    // Preload the counterpart look for instant switching
    preloadImg(IMG((look === "visual" ? "native" : "visual") + "-" + shot));
  }
  document.querySelectorAll("[data-look]").forEach(function (el) {
    el.addEventListener("click", function () { look = el.dataset.look; shoot(); });
  });
  document.querySelectorAll("[data-shot]").forEach(function (el) {
    el.addEventListener("pointerenter", function () { preloadImg(IMG(look + "-" + el.dataset.shot)); });
    el.addEventListener("click", function () { shot = el.dataset.shot; shoot(); });
  });

  // Modal <dialog> lightbox with closedby="any" + Safari pointer fallback
  var lb = document.getElementById("lightbox"), lbImg = document.getElementById("lb-img"), lbCap = document.getElementById("lb-caption");
  function openLightbox(src, alt, caption) {
    if (!lb || !lb.showModal) return;
    lbImg.src = src;
    lbImg.alt = alt;
    lbCap.textContent = caption;
    lb.showModal();
  }
  document.getElementById("zoom-shot").addEventListener("click", function () {
    openLightbox(img.src, img.alt, looks[look] + " — " + said.textContent);
  });
  document.getElementById("zoom-setup").addEventListener("click", function () {
    var setupTxt = document.querySelector("[data-t=setup]");
    openLightbox(setupImg.src, setupImg.alt, setupTxt ? setupTxt.textContent : "STEMwerk Setup");
  });
  if (lb && !("closedBy" in HTMLDialogElement.prototype)) {
    var outside = function (e) {
      var r = lb.getBoundingClientRect();
      return e.clientX < r.left || e.clientX > r.right || e.clientY < r.top || e.clientY > r.bottom;
    };
    var downOut = false;
    lb.addEventListener("pointerdown", function (e) { downOut = outside(e); });
    lb.addEventListener("pointerup", function (e) { if (downOut && outside(e)) lb.close(); });
  }

  // Detect visitor's OS to highlight the matching row in #download
  (function () {
    var ua = (navigator.userAgentData && navigator.userAgentData.platform) || navigator.platform || navigator.userAgent || "";
    var os = /Win/i.test(ua) ? "win" : (/Mac/i.test(ua) && !/iPhone|iPad/i.test(ua)) ? "mac" : /Linux|X11/i.test(ua) && !/Android/i.test(ua) ? "lin" : null;
    if (!os) return;
    var row = document.querySelector('.system[data-os="' + os + '"]');
    if (row) {
      row.classList.add("is-yours");
      var badge = row.querySelector(".yours");
      if (badge) badge.hidden = false;
    }
  })();

  // Light and dark theme toggle
  var theme = document.getElementById("theme");
  function themeLabel() {
    var label = T(root.getAttribute("data-theme") === "dark" ? "to_light" : "to_dark");
    theme.setAttribute("aria-label", label);
    theme.dataset.say = label;
  }
  theme.addEventListener("click", function () {
    var next = root.getAttribute("data-theme") === "dark" ? "light" : "dark";
    root.setAttribute("data-theme", next);
    save("stemwerk-theme", next);
    themeLabel();
  });

  // Sync ARIA labels, meta description, URL ?lang=, and visible texts
  var metaDesc = document.getElementById("meta-desc");
  function syncAria() {
    var map = [
      ["nav-main", "aria_nav"],
      ["lang-group", "aria_lang"],
      ["facts-list", "aria_facts"],
      ["model", "aria_model"],
      ["look-group", "aria_look"],
      ["win-group", "aria_win"],
      ["clip", "aria_clip"],
      ["vid-play", "aria_play_vid"],
      ["zoom-shot", "aria_zoom"],
      ["zoom-setup", "aria_zoom_setup"]
    ];
    map.forEach(function (pair) {
      var el = document.getElementById(pair[0]);
      if (el) el.setAttribute("aria-label", T(pair[1]));
    });
  }

  function speak(l, updateUrl) {
    lang = l;
    root.lang = l === "pt" ? "pt-BR" : l;
    document.title = T("title");
    document.querySelectorAll("[data-version]").forEach(function (el) { el.textContent = "v" + VERSION; });
    if (metaDesc) metaDesc.setAttribute("content", T("desc"));
    document.querySelectorAll("[data-t]").forEach(function (el) {
      el.innerHTML = lang === "en" ? english[el.dataset.t] : T(el.dataset.t);
    });
    document.querySelectorAll("[data-lang]").forEach(function (el) {
      el.setAttribute("aria-pressed", String(el.dataset.lang === l));
    });
    if (updateUrl && history.replaceState) {
      var url = new URL(location.href);
      if (l === "en" && !initialUrlLang) url.searchParams.delete("lang");
      else url.searchParams.set("lang", l);
      history.replaceState(null, "", url.pathname + url.search + url.hash);
    }
    syncAria();
    show(current, false);
    shoot();
    themeLabel();
    updatePlayBtnText();
  }
  document.querySelectorAll("[data-lang]").forEach(function (el) {
    el.addEventListener("click", function () {
      save("stemwerk-lang", el.dataset.lang);
      speak(el.dataset.lang, true);
    });
  });
  speak(lang, false);

  // Tooltips for mouse, keyboard and dotted terms
  var tip = document.getElementById("tip"), tipFor = null, tipWait = null;
  function hideTip() {
    clearTimeout(tipWait);
    if (tipFor) tipFor.removeAttribute("aria-describedby");
    tipFor = null;
    tip.hidden = true;
  }
  function showTip(el) {
    hideTip();
    var txt = el.dataset.say || fmt(el.dataset.tip, VERSION);
    if (!txt) return;
    tip.textContent = txt;
    tip.hidden = false;
    tipFor = el;
    if (el.dataset.tip) el.setAttribute("aria-describedby", "tip");
    var r = el.getClientRects()[0];
    if (!r) { hideTip(); return; }
    var w = tip.offsetWidth, h = tip.offsetHeight, page = root.clientWidth;
    tip.style.left = Math.max(8, Math.min(page - w - 8, r.left + r.width / 2 - w / 2)) + "px";
    tip.style.top = (r.bottom + h + 16 > window.innerHeight ? r.top - h - 8 : r.bottom + 8) + "px";
  }
  function tipOf(e) { return e.target && e.target.closest ? e.target.closest("[data-tip],[data-say]") : null; }
  document.addEventListener("pointerover", function (e) {
    if (e.pointerType !== "mouse") return;
    var el = tipOf(e);
    if (el === tipFor && el) return;
    hideTip();
    if (el) tipWait = setTimeout(function () { showTip(el); }, 320);
  });
  document.addEventListener("focusin", function (e) {
    var el = tipOf(e);
    if (el && (el.classList.contains("term") || el.matches(":focus-visible"))) showTip(el); else hideTip();
  });
  document.addEventListener("focusout", hideTip);
  document.addEventListener("click", function (e) { var el = tipOf(e); if (!el || !el.classList.contains("term")) hideTip(); });
  document.addEventListener("keydown", function (e) { if (e.key === "Escape") hideTip(); });
  window.addEventListener("scroll", hideTip, { passive: true });

  // Screen recording video: clear play overlay + optional viewport autoplay when not reduced-motion
  var clip = document.getElementById("clip"), vidBox = document.getElementById("vid-box"), vidPlay = document.getElementById("vid-play"), stopped = false;
  if (clip && vidBox) {
    clip.addEventListener("play", function () {
      stopped = false;
      vidBox.classList.add("played");
    });
    if (vidPlay) {
      vidPlay.addEventListener("click", function () {
        vidBox.classList.add("played");
        var p = clip.play();
        if (p) p.catch(function () {});
      });
    }
    if ("IntersectionObserver" in window && !still.matches) {
      var auto = false;
      clip.addEventListener("pause", function () { if (!auto) stopped = true; auto = false; });
      new IntersectionObserver(function (e) {
        if (e[0].isIntersecting) {
          if (!stopped) {
            var p = clip.play();
            if (p) p.catch(function () {});
          }
        } else if (!clip.paused) {
          auto = true;
          clip.pause();
        }
      }, { threshold: 0.45 }).observe(clip);
    }
  }

  // Copy ReaPack URL with clipboard API + fallback selection copy
  var copy = document.getElementById("copy"), repo = document.getElementById("repo");
  if (copy && repo) {
    copy.hidden = false;
    copy.addEventListener("click", function () {
      var text = repo.textContent;
      var done = function () {
        copy.textContent = T("copied");
        setTimeout(function () { copy.textContent = T("copy"); }, 2000);
      };
      if (navigator.clipboard && navigator.clipboard.writeText) {
        navigator.clipboard.writeText(text).then(done).catch(function () { fallbackCopy(done); });
      } else {
        fallbackCopy(done);
      }
    });
  }
  function fallbackCopy(done) {
    try {
      var range = document.createRange();
      range.selectNodeContents(repo);
      var sel = window.getSelection();
      sel.removeAllRanges();
      sel.addRange(range);
      if (document.execCommand("copy")) done();
    } catch (e) {}
  }
})();

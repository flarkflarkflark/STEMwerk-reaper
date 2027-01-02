(function () {
  "use strict";
  var root = document.documentElement;
  function save(key, value) { try { localStorage.setItem(key, value); } catch (e) {} }

  // Language: from the address (?lang=nl), an earlier choice or the browser. English is in the page itself.
  var english = {}, lang = "en";
  document.querySelectorAll("[data-t]").forEach(function (el) { english[el.dataset.t] = el.innerHTML; });
  function T(key) { return (TEXTS[lang] && TEXTS[lang][key]) || TEXTS.en[key] || english[key] || key; }
  (function () {
    var asked = (/[?&]lang=(\w\w)/.exec(location.search) || [])[1], kept = null;
    try { kept = localStorage.getItem("stemwerk-lang"); } catch (e) {}
    var wish = [asked, kept].concat((navigator.languages || [navigator.language || "en"]).map(function (l) { return l.slice(0, 2).toLowerCase(); }));
    for (var i = 0; i < wish.length; i++) if (wish[i] && TEXTS[wish[i]]) { lang = wish[i]; break; }
  })();

  // The drawn song: 8 bars, N points. Every part has its own envelope, and a mix is the sum of its parts.
  var N = 1024, BAR = N / 8, BEAT = BAR / 4;
  var seed = 7;
  function rnd() { seed = (seed * 16807) % 2147483647; return seed / 2147483647; }
  function empty() { return new Float32Array(N); }
  function hit(a, at, size, decay) {
    for (var i = Math.max(0, Math.round(at)); i < N; i++) {
      var v = size * Math.exp(-(i - at) / decay);
      if (v < 0.004) break;
      a[i] = Math.max(a[i], v);
    }
  }
  function phrase(a, from, to, size) {
    var s = Math.round(from * BAR), e = Math.round(to * BAR), syl = 0, len = 1;
    for (var i = s, k = 0; i < e; i++, k++) {
      if (k >= len) { k = 0; len = 9 + rnd() * 20; syl = 0.45 + rnd() * 0.55; }
      var v = size * syl * Math.pow(Math.sin(Math.PI * Math.min(1, (k + 1) / len)), 0.6);
      a[i] = Math.max(a[i], v);
    }
  }
  function sum() {
    var a = empty();
    for (var j = 0; j < arguments.length; j++) for (var i = 0; i < N; i++) a[i] += arguments[j][i] * arguments[j][i];
    for (i = 0; i < N; i++) a[i] = Math.sqrt(a[i]);
    return a;
  }

  var P = { kick: empty(), snare: empty(), toms: empty(), hat: empty(), ride: empty(), crash: empty(),
            bass: empty(), other: empty(), vocals: empty(), reverb: empty() }, b, q, i;
  for (b = 0; b < 8; b++) {
    hit(P.kick, b * BAR, 0.95, 7); hit(P.kick, b * BAR + 2 * BEAT, 0.9, 7); hit(P.kick, b * BAR + 2.5 * BEAT, 0.7, 7);
    hit(P.snare, b * BAR + BEAT, 0.85, 8); hit(P.snare, b * BAR + 3 * BEAT, 0.88, 8);
    for (q = 0; q < 8; q++) {
      if (b < 4) hit(P.hat, b * BAR + q * BEAT / 2, q % 2 ? 0.5 : 0.34, 3);
      else if (q % 2 === 0) hit(P.ride, b * BAR + q * BEAT / 2, 0.42, 16);
    }
    [0, 0.75, 1.5, 2.5, 3].forEach(function (x) {
      var s = b * BAR + x * BEAT, size = 0.5 + rnd() * 0.18;
      for (i = Math.round(s); i < s + 0.62 * BEAT && i < N; i++) P.bass[i] = size * (1 - 0.35 * (i - s) / BEAT);
    });
  }
  [3, 3.25, 3.5, 3.75].forEach(function (x, n) {
    hit(P.toms, 3 * BAR + x * BEAT, 0.6 + n * 0.08, 10); hit(P.toms, 7 * BAR + x * BEAT, 0.6 + n * 0.08, 12);
  });
  hit(P.crash, 0, 0.7, 60); hit(P.crash, 4 * BAR, 0.75, 60);
  // "Other" holds the guitar, the piano and the rest; the 6-Stem model takes them apart.
  P.guitar = empty(); P.piano = empty(); P.rest = empty();
  for (b = 0; b < 8; b++) {
    for (q = 0; q < 8; q++) if (q !== 4) hit(P.guitar, b * BAR + q * BEAT / 2, (q % 2 ? 0.26 : 0.36) + rnd() * 0.06, 15);
    [0, 1.5, 3].forEach(function (x) { if (b % 4 !== 1 || x === 0) hit(P.piano, b * BAR + x * BEAT, 0.38 + rnd() * 0.1, 30); });
  }
  for (i = 0; i < N; i++) P.rest[i] = 0.17 + 0.08 * Math.sin(i / BAR * Math.PI) + 0.03 * Math.sin(i / 11);
  P.other = sum(P.guitar, P.piano, P.rest);
  phrase(P.vocals, 0.9, 1.9, 0.8); phrase(P.vocals, 2.2, 3.7, 0.85); phrase(P.vocals, 4.3, 5.6, 0.95); phrase(P.vocals, 6, 7.2, 0.9);
  for (i = 1; i < N; i++) P.reverb[i] = Math.max(P.reverb[i - 1] * 0.978, P.vocals[i] * 0.42);

  var drums = sum(P.kick, P.snare, P.toms, P.hat, P.ride, P.crash);
  var instrumental = sum(drums, P.bass, P.other);
  var song = sum(instrumental, P.vocals);
  var kit = [["Kick", "#e67846", P.kick], ["Snare", "#f0be50", P.snare], ["Toms", "#78c878", P.toms],
             ["Hi-Hat", "#5abee6", P.hat], ["Ride", "#9682f0", P.ride], ["Crash", "#f078b4", P.crash]];
  var flows = {
    stem: [["t_song", "#a9b3b1", song], ["t_vocals", "#ff6464", P.vocals], ["t_drums", "#64c8ff", drums], ["t_bass", "#9664ff", P.bass], ["t_other", "#64ff96", P.other]],
    stem6: [["t_song", "#a9b3b1", song], ["t_vocals", "#ff6464", P.vocals], ["t_drums", "#64c8ff", drums], ["t_bass", "#9664ff", P.bass], ["t_other", "#64ff96", P.rest], ["t_guitar", "#ffb450", P.guitar], ["t_piano", "#ff78c8", P.piano]],
    kit: [["t_song", "#a9b3b1", song]].concat(kit),
    direct: [["t_drumtrack", "#a9b3b1", drums]].concat(kit),
    hq: [["t_song", "#a9b3b1", song], ["t_vocals", "#ff6464", P.vocals], ["t_instr", "#64ff96", instrumental]],
    dereverb: [["t_song", "#a9b3b1", song], ["t_dry", "#ffcd5a", P.vocals], ["t_reverb", "#78aaff", P.reverb], ["t_instr", "#64ff96", instrumental]]
  };

  var view = document.getElementById("view"), lanes, rows = [], current = "stem", six = false, run = 0;
  var still = window.matchMedia("(prefers-reduced-motion: reduce)");
  var ruler = document.createElement("div");
  ruler.className = "ruler";
  for (b = 1; b <= 8; b++) { var n = document.createElement("span"); n.textContent = b; ruler.appendChild(n); }
  lanes = document.createElement("div");
  lanes.className = "lanes";
  view.appendChild(ruler); view.appendChild(lanes);

  function paint(row, upTo) {
    var c = row.canvas, w = c.clientWidth, h = c.clientHeight, d = Math.min(2, window.devicePixelRatio || 1);
    if (!w || !h) return;
    if (c.width !== Math.round(w * d) || c.height !== Math.round(h * d)) { c.width = Math.round(w * d); c.height = Math.round(h * d); }
    var g = c.getContext("2d");
    g.setTransform(d, 0, 0, d, 0, 0);
    g.clearRect(0, 0, w, h);
    var end = w * upTo;
    if (end < 1) return;
    g.fillStyle = row.color;
    g.fillRect(0, 3, end, h - 6);
    g.fillStyle = "rgba(12,16,16,.86)";
    var mid = h / 2, top = (h - 14) / 2;
    for (var x = 0; x < end; x++) {
      var a = Math.floor(x / w * N), z = Math.max(a + 1, Math.floor((x + 1) / w * N)), v = 0;
      for (var i = a; i < z && i < N; i++) v = Math.max(v, row.data[i]);
      var grain = 0.72 + 0.28 * Math.abs(Math.sin(x * 12.9898) * 43758.5453 % 1);
      var s = Math.max(0.6, Math.min(1, v * 0.82) * grain * top);
      g.fillRect(x, mid - s, 1, 2 * s);
    }
  }
  function show(id, animate) {
    current = id;
    document.querySelectorAll("[data-wf]").forEach(function (el) { el.setAttribute("aria-pressed", String(el.dataset.wf === id)); });
    document.querySelectorAll("[data-says]").forEach(function (el) { el.classList.toggle("on", el.dataset.says === id); });
    document.getElementById("model").hidden = id !== "stem";
    document.querySelectorAll("[data-six]").forEach(function (el) { el.setAttribute("aria-pressed", String((el.dataset.six === "1") === six)); });
    lanes.textContent = "";
    rows = flows[id === "stem" && six ? "stem6" : id].map(function (t, k) {
      var lane = document.createElement("div"), name = document.createElement("div"), no = document.createElement("b"), c = document.createElement("canvas");
      lane.className = k ? "lane" : "lane src";
      lane.style.setProperty("--c", t[1]);
      name.className = "name"; no.textContent = k + 1;
      name.appendChild(no); name.appendChild(document.createTextNode(/^t_/.test(t[0]) ? T(t[0]) : t[0]));
      lane.appendChild(name); lane.appendChild(c); lanes.appendChild(lane);
      return { canvas: c, color: t[1], data: t[2] };
    });
    var mine = ++run, t0 = null;
    if (!animate || still.matches) { rows.forEach(function (r) { paint(r, 1); }); return; }
    paint(rows[0], 1);
    // The stems are written from left to right, as they would be rendered.
    (function frame(t) {
      if (mine !== run) return;
      if (t0 === null && t) t0 = t;
      var p = t ? Math.min(1, (t - t0) / 650) : 0;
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
    wait = setTimeout(function () { run++; rows.forEach(function (r) { paint(r, 1); }); }, 80);
  });

  // One window at a time: the look and the screen are chosen separately.
  var alts = {
    simple: "the STEMwerk window, Simple view with workflow, stems, model, device and output",
    advanced: "the STEMwerk window, Advanced view with all choices for output, storage and what happens afterwards",
    welcome: "the Help window, with a short description of the five workflows",
    quickstart: "Help, Quick Start: select audio, choose a workflow, choose the stems and click Process",
    stems: "Help, Stems: the tracks of each workflow, and the three quality settings",
    files: "Help, Files: what is processed, where the stems are kept and how to report a problem",
    modes: "Help, UI Modes: the two looks and how to switch",
    gallery: "the Gallery, with a colorful triangle made of triangles",
    about: "Help, About: the version, thanks to the makers of the models, and links"
  };
  var looks = { native: "REAPER Native", visual: "flarkAUDIO Visual" };
  var look = "visual", shot = "simple", img = document.getElementById("shot"), said = document.getElementById("shot-text");
  function IMG(name) { return "assets/" + name + ".webp"; }
  function shoot() {
    var s = shot === "extra" ? (look === "native" ? "modes" : "gallery") : shot;
    img.src = IMG(look + "-" + shot);
    img.alt = "In the " + looks[look] + " look: " + alts[s];
    said.textContent = T("s_" + s);
    document.querySelectorAll("[data-look]").forEach(function (el) { el.setAttribute("aria-pressed", String(el.dataset.look === look)); });
    document.querySelectorAll("[data-shot]").forEach(function (el) {
      el.setAttribute("aria-pressed", String(el.dataset.shot === shot));
      if (el.dataset.shot === "extra") el.textContent = look === "native" ? "UI Modes" : "Gallery";
    });
  }
  document.querySelectorAll("[data-look]").forEach(function (el) { el.addEventListener("click", function () { look = el.dataset.look; shoot(); }); });
  document.querySelectorAll("[data-shot]").forEach(function (el) { el.addEventListener("click", function () { shot = el.dataset.shot; shoot(); }); });

  // Light and dark, with the same moon and sun as in STEMwerk.
  var theme = document.getElementById("theme");
  function themeLabel() {
    var label = T(root.getAttribute("data-theme") === "dark" ? "to_light" : "to_dark");
    theme.setAttribute("aria-label", label); theme.dataset.say = label;
  }
  theme.addEventListener("click", function () {
    var next = root.getAttribute("data-theme") === "dark" ? "light" : "dark";
    root.setAttribute("data-theme", next); save("stemwerk-theme", next); themeLabel();
  });

  function speak(l) {
    lang = l;
    root.lang = l === "pt" ? "pt-BR" : l;
    document.title = T("title");
    document.querySelectorAll("[data-t]").forEach(function (el) { el.innerHTML = lang === "en" ? english[el.dataset.t] : T(el.dataset.t); });
    document.querySelectorAll("[data-lang]").forEach(function (el) { el.setAttribute("aria-pressed", String(el.dataset.lang === l)); });
    show(current, false); shoot(); themeLabel();
  }
  document.querySelectorAll("[data-lang]").forEach(function (el) {
    el.addEventListener("click", function () { save("stemwerk-lang", el.dataset.lang); speak(el.dataset.lang); });
  });
  speak(lang);

  // Tooltips, for the mouse, the keyboard and a tap on a dotted word.
  var tip = document.getElementById("tip"), tipFor = null, tipWait = null;
  function hideTip() {
    clearTimeout(tipWait);
    if (tipFor) tipFor.removeAttribute("aria-describedby");
    tipFor = null; tip.hidden = true;
  }
  function showTip(el) {
    hideTip();
    tip.textContent = el.dataset.say || T(el.dataset.tip);
    tip.hidden = false; tipFor = el;
    if (el.dataset.tip) el.setAttribute("aria-describedby", "tip");
    var r = el.getClientRects()[0], w = tip.offsetWidth, h = tip.offsetHeight, page = root.clientWidth;
    tip.style.left = Math.max(8, Math.min(page - w - 8, r.left + r.width / 2 - w / 2)) + "px";
    tip.style.top = (r.bottom + h + 16 > window.innerHeight ? r.top - h - 8 : r.bottom + 8) + "px";
  }
  function tipOf(e) { return e.target.closest ? e.target.closest("[data-tip],[data-say]") : null; }
  document.addEventListener("pointerover", function (e) {
    if (e.pointerType !== "mouse") return;
    var el = tipOf(e);
    if (el === tipFor && el) return;
    hideTip();
    if (el) tipWait = setTimeout(function () { showTip(el); }, 350);
  });
  document.addEventListener("focusin", function (e) {
    var el = tipOf(e);
    if (el && (el.classList.contains("term") || el.matches(":focus-visible"))) showTip(el); else hideTip();
  });
  document.addEventListener("focusout", hideTip);
  document.addEventListener("click", function (e) { var el = tipOf(e); if (!el || !el.classList.contains("term")) hideTip(); });
  document.addEventListener("keydown", function (e) { if (e.key === "Escape") hideTip(); });
  window.addEventListener("scroll", hideTip, { passive: true });

  // The recording plays only while it is in view, and not at all with reduced motion.
  var clip = document.getElementById("clip"), stopped = false;
  if (clip && "IntersectionObserver" in window && !still.matches) {
    var auto = false;
    clip.addEventListener("pause", function () { if (!auto) stopped = true; auto = false; });
    clip.addEventListener("play", function () { stopped = false; });
    new IntersectionObserver(function (e) {
      if (e[0].isIntersecting) { if (!stopped) { var p = clip.play(); if (p) p.catch(function () {}); } }
      else if (!clip.paused) { auto = true; clip.pause(); }
    }, { threshold: 0.4 }).observe(clip);
  }

  var copy = document.getElementById("copy");
  if (navigator.clipboard) {
    copy.hidden = false;
    copy.addEventListener("click", function () {
      navigator.clipboard.writeText(document.getElementById("repo").textContent).then(function () {
        copy.textContent = T("copied");
        setTimeout(function () { copy.textContent = T("copy"); }, 2000);
      });
    });
  }
})();

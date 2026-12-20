/* Motion layer: progress bar, word-by-word headlines, photos that open and drift,
   rain and current overlays, count-up numbers, and flowing water on the basin map.
   Purely decorative: every number on the page is still written in the HTML. */
(function () {
  "use strict";
  var reduce = matchMedia("(prefers-reduced-motion: reduce)").matches;

  /* ---------------------------------------------------------- progress bar */
  var bar = document.createElement("div");
  bar.className = "progress"; bar.setAttribute("aria-hidden", "true");
  document.body.appendChild(bar);

  /* ---------------------------------------------- headlines, word by word */
  function splitWords(h) {
    var i = 0;
    function walk(node) {
      Array.prototype.slice.call(node.childNodes).forEach(function (n) {
        if (n.nodeType === 3) {
          var frag = document.createDocumentFragment();
          n.textContent.split(/(\s+)/).forEach(function (part) {
            if (!part) return;
            if (/^\s+$/.test(part)) { frag.appendChild(document.createTextNode(part)); return; }
            var w = document.createElement("span"); w.className = "w";
            var inner = document.createElement("span"); inner.textContent = part; inner.style.setProperty("--i", i++);
            w.appendChild(inner); frag.appendChild(w);
          });
          n.parentNode.replaceChild(frag, n);
        } else if (n.nodeType === 1) walk(n);
      });
    }
    h.setAttribute("aria-label", h.textContent.replace(/\s+/g, " ").trim());
    walk(h);
    h.classList.add("split");
  }
  var heads = Array.prototype.slice.call(document.querySelectorAll(".title-h1, .chapter h2.sc-display, .interlude .big-years"));
  if (!reduce) heads.forEach(splitWords);

  /* --------------------------------------------------- rain over a photo */
  Array.prototype.forEach.call(document.querySelectorAll(".rainfall"), function (box) {
    if (reduce) return;
    for (var k = 0; k < 70; k++) {
      var drop = document.createElement("i");
      drop.style.setProperty("--x", (Math.random() * 110) + "%");
      drop.style.setProperty("--d", (0.55 + Math.random() * 0.5).toFixed(2) + "s");
      drop.style.setProperty("--dl", (-Math.random() * 2).toFixed(2) + "s");
      drop.style.setProperty("--o", (0.35 + Math.random() * 0.6).toFixed(2));
      box.appendChild(drop);
    }
  });

  /* ---------------------------------------------------------- count up */
  function countUp(el) {
    var to = parseFloat(el.getAttribute("data-count")), dec = (el.getAttribute("data-count").split(".")[1] || "").length;
    var pre = el.getAttribute("data-pre") || "", post = el.getAttribute("data-post") || "";
    var fmt = function (v) { return pre + v.toLocaleString("en-US", { minimumFractionDigits: dec, maximumFractionDigits: dec }) + post; };
    if (reduce) { el.textContent = fmt(to); return; }
    var t0 = null, dur = 1600;
    function step(t) {
      if (t0 === null) t0 = t;
      var p = Math.min(1, (t - t0) / dur), e = 1 - Math.pow(1 - p, 3);
      el.textContent = fmt(to * e);
      if (p < 1) requestAnimationFrame(step);
    }
    requestAnimationFrame(step);
  }

  /* ------------------------------------------- things that start on entry */
  var watch = Array.prototype.slice.call(document.querySelectorAll(".photo-band, .split, [data-count], .chap-no"));
  if ("IntersectionObserver" in window) {
    var io = new IntersectionObserver(function (es) {
      es.forEach(function (e) {
        if (!e.isIntersecting) return;
        var t = e.target;
        if (t.classList.contains("photo-band")) t.classList.add("open");
        if (t.classList.contains("split")) t.classList.add("go");
        if (t.classList.contains("chap-no")) t.classList.add("sc-in");
        if (t.hasAttribute("data-count")) countUp(t);
        io.unobserve(t);
      });
    }, { threshold: 0.18, rootMargin: "0px 0px -6% 0px" });
    watch.forEach(function (t) { io.observe(t); });
  } else watch.forEach(function (t) { t.classList.add("open", "go", "sc-in"); if (t.hasAttribute("data-count")) countUp(t); });
  // the title is above the fold: start it at once
  requestAnimationFrame(function () { Array.prototype.forEach.call(document.querySelectorAll(".title-page .split"), function (h) { h.classList.add("go"); }); });

  /* ------------------------------------------------ scroll-driven drift */
  var imgs = Array.prototype.slice.call(document.querySelectorAll(".photo-frame img"));
  var queued = false;
  function onScroll() {
    queued = false;
    var max = document.documentElement.scrollHeight - innerHeight;
    bar.style.setProperty("--prog", max > 0 ? (scrollY / max).toFixed(4) : 0);
    if (reduce) return;
    imgs.forEach(function (img) {
      var r = img.parentNode.getBoundingClientRect();
      if (r.bottom < -100 || r.top > innerHeight + 100) return;
      var mid = (r.top + r.height / 2 - innerHeight / 2) / innerHeight; // -1 .. 1
      img.style.setProperty("--py", (mid * -60).toFixed(1));
    });
  }
  addEventListener("scroll", function () { if (!queued) { queued = true; requestAnimationFrame(onScroll); } }, { passive: true });
  addEventListener("resize", onScroll);
  onScroll();

  /* ------------------------------- water flowing along the basin's river */
  var basin = document.getElementById("basinSvg");
  if (basin && !reduce && "MutationObserver" in window) {
    var mo = new MutationObserver(function () {
      var mains = basin.querySelectorAll("path.main");
      if (!mains.length) return;
      mo.disconnect();
      Array.prototype.forEach.call(mains, function (p) {
        var c = p.cloneNode(); c.setAttribute("class", "main-flow"); c.setAttribute("aria-hidden", "true");
        p.parentNode.insertBefore(c, p.nextSibling);
      });
    });
    mo.observe(basin, { childList: true, subtree: true });
  }
})();

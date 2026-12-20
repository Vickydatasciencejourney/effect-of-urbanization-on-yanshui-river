/* Story page: draws every figure from the same data files the dashboard reads.
   If a file cannot be loaded, the figures fall back to the values below, which are the
   results in data/basin.json on 18 December 2026. */
(function () {
  "use strict";

  var FALLBACK = {
    rain: [15.26, 18.29, 27.7, 59.63, 154.04, 339.99, 308.03, 388.25, 154.56, 25.53, 15.28, 10.49],
    flow: [1.88, 1.79, 1.54, 2.12, 5.03, 19.02, 15.79, 23.66, 12.81, 3.7, 2.43, 1.83],
    floods: { labels: [2021, 2022, 2023, 2024, 2025], values: [75, 1, 37, 205, 225] },
    built: [[1975, 28.6, 7.0], [1980, 31.1, 7.6], [1985, 34.1, 8.4], [1990, 37.6, 9.3], [1995, 43.6, 10.7],
            [2000, 50.0, 12.3], [2005, 52.8, 13.0], [2010, 55.6, 13.7], [2015, 58.1, 14.3], [2020, 59.0, 14.5]]
  };
  var MONTHS = ["Jan", "Feb", "Mar", "Apr", "May", "Jun", "Jul", "Aug", "Sep", "Oct", "Nov", "Dec"];
  var NS = "http://www.w3.org/2000/svg";
  var reduce = matchMedia("(prefers-reduced-motion: reduce)").matches;

  function $(id) { return document.getElementById(id); }
  function el(name, attrs, parent) {
    var node = document.createElementNS(NS, name);
    for (var k in attrs) node.setAttribute(k, attrs[k]);
    if (parent) parent.appendChild(node);
    return node;
  }
  function text(parent, x, y, value, cls, anchor) {
    var t = el("text", { x: x, y: y, "class": cls, "text-anchor": anchor || "middle" }, parent);
    t.textContent = value;
    return t;
  }
  function load(path) {
    return fetch(path).then(function (r) { if (!r.ok) throw new Error(path); return r.json(); }).catch(function () { return null; });
  }
  function series(results, key) {
    var r = results && results[key];
    return r && r.series && r.series.values ? r.series : null;
  }

  ScrollCraft.mount(document.body);

  /* ---------------------------------------------------------------- folio */
  var folio = document.querySelector(".folio");
  var links = Array.prototype.slice.call(document.querySelectorAll(".folio ol a"));
  var parts = Array.prototype.slice.call(document.querySelectorAll("[data-chapter]"));
  function updateFolio() {
    var mid = innerHeight * 0.42, current = parts[0];
    parts.forEach(function (p) { if (p.getBoundingClientRect().top <= mid) current = p; });
    var id = current.getAttribute("data-chapter");
    var link = null;
    links.forEach(function (a) {
      var on = a.getAttribute("data-ch") === id;
      if (on) link = a;
      if (on) a.setAttribute("aria-current", "true"); else a.removeAttribute("aria-current");
    });
    $("folioNum").textContent = link ? link.firstElementChild.textContent : "";
    $("folioName").textContent = link ? link.lastChild.textContent.trim() : (id === "colophon" ? "Sources" : "Yanshui River");
    // The folio is one colour for its top part and one for its link at the bottom, each taken
    // from the ground that is under it at that moment.
    folio.classList.toggle("on-dark", groundAt(folio.querySelector("ol").getBoundingClientRect().top + 40, current));
    folio.classList.toggle("cta-on-dark", groundAt(folio.querySelector(".folio-cta").getBoundingClientRect().top + 8, current));
  }
  function groundAt(y, fallback) {
    var hit = null;
    parts.forEach(function (p) { var r = p.getBoundingClientRect(); if (r.top <= y && r.bottom > y) hit = p; });
    return (hit || fallback).classList.contains("ground-night");
  }
  var folioQueued = false;
  addEventListener("scroll", function () {
    if (folioQueued) return;
    folioQueued = true;
    requestAnimationFrame(function () { folioQueued = false; updateFolio(); });
  }, { passive: true });
  addEventListener("resize", updateFolio);
  updateFolio();

  /* -------------------------------------------------------- map projection */
  function ringOf(outline) { return outline.features[0].geometry.coordinates[0]; }
  function inside(lon, lat, ring) {
    var hit = false;
    for (var i = 0, j = ring.length - 1; i < ring.length; j = i++) {
      var xi = ring[i][0], yi = ring[i][1], xj = ring[j][0], yj = ring[j][1];
      if ((yi > lat) !== (yj > lat) && lon < (xj - xi) * (lat - yi) / (yj - yi) + xi) hit = !hit;
    }
    return hit;
  }
  function pathOf(coords, project, close) {
    var d = "";
    for (var i = 0; i < coords.length; i++) {
      var p = project(coords[i][0], coords[i][1]);
      d += (i ? "L" : "M") + p[0].toFixed(1) + " " + p[1].toFixed(1);
    }
    return close ? d + "Z" : d;
  }

  /* ------------------------------------------------------ chapter 1: basin */
  function drawBasin(outline, rivers) {
    var svg = $("basinSvg"), ring = ringOf(outline);
    var minX = 180, maxX = -180, minY = 90, maxY = -90;
    ring.forEach(function (c) { minX = Math.min(minX, c[0]); maxX = Math.max(maxX, c[0]); minY = Math.min(minY, c[1]); maxY = Math.max(maxY, c[1]); });
    var k = Math.cos((minY + maxY) / 2 * Math.PI / 180), W = 600, H = 450, pad = 16;
    var s = Math.min((W - 2 * pad) / ((maxX - minX) * k), (H - 2 * pad) / (maxY - minY));
    var ox = (W - (maxX - minX) * k * s) / 2, oy = (H - (maxY - minY) * s) / 2;
    function project(lon, lat) { return [ox + (lon - minX) * k * s, oy + (maxY - lat) * s]; }
    var clip = el("clipPath", { id: "basinClip" }, el("defs", {}, svg));
    el("path", { d: pathOf(ring, project, true) }, clip);
    el("path", { d: pathOf(ring, project, true), "class": "land" }, svg);
    var water = el("g", { "clip-path": "url(#basinClip)" }, svg);
    (rivers ? rivers.features : []).forEach(function (f) {
      var main = f.properties.kind === "main", g = f.geometry;
      if (g.type === "LineString") el("path", { d: pathOf(g.coordinates, project), "class": main ? "main" : "stream" }, water);
      else if (g.type === "Polygon") el("path", { d: pathOf(g.coordinates[0], project, true), fill: "#155fb0", opacity: main ? .9 : .5 }, water);
    });
    [["Xinhua", 120.31, 23.04], ["Yongkang", 120.255, 23.03], ["Annan", 120.15, 23.05]].forEach(function (p) {
      var at = project(p[1], p[2]);
      text(svg, at[0], at[1], p[0], "place");
    });
    var sea = project(minX, (minY + maxY) / 2 - 0.02);
    text(svg, sea[0] + 4, sea[1], "Taiwan Strait", "sea", "start");
  }

  /* ------------------------------------------------- chapter 3: the city */
  var cityStep = function () { return false; };
  function drawCity(outline, overlays, built) {
    var canvas = $("cityCanvas"), ctx = canvas.getContext("2d");
    var years = Object.keys((overlays && overlays.built_up) || {}).map(Number).sort();
    var cols = 201, rows = 151, west = 120.06, north = 23.18, step = 0.002;
    var CW = 740, CH = 604;                                   // degrees of longitude are 0.92 as long here
    canvas.width = CW; canvas.height = CH;
    var sx = CW / cols, sy = CH / rows;
    function project(lon, lat) { return [(lon - west) / step * sx + sx / 2, (north - lat) / step * sy + sy / 2]; }
    var ring = ringOf(outline);

    var mask = new Uint8Array(cols * rows);
    for (var r = 0; r < rows; r++) for (var c = 0; c < cols; c++) mask[r * cols + c] = inside(west + c * step, north - r * step, ring) ? 1 : 0;

    var grids = years.map(function (y) {
      var raw = atob(overlays.built_up[String(y)]), out = new Uint8Array(raw.length);
      for (var i = 0; i < raw.length; i++) out[i] = raw.charCodeAt(i);
      return out;
    });

    var small = document.createElement("canvas"); small.width = cols; small.height = rows;
    var sctx = small.getContext("2d"), img = sctx.createImageData(cols, rows);
    var LAND = [22, 41, 36], OUT = [14, 26, 23], BUILT = [232, 104, 60], FULL = 60;

    var outlinePath = new Path2D(), towns = new Path2D(), riverPath = new Path2D();
    ring.forEach(function (p, i) { var q = project(p[0], p[1]); if (i) outlinePath.lineTo(q[0], q[1]); else outlinePath.moveTo(q[0], q[1]); });
    outlinePath.closePath();
    ((overlays && overlays.townships) || []).forEach(function (t) {
      (t.lines || []).forEach(function (line) {
        line.forEach(function (p, i) { var q = project(p[0], p[1]); if (i) towns.lineTo(q[0], q[1]); else towns.moveTo(q[0], q[1]); });
      });
    });

    function paint(pos) {
      var i = Math.min(Math.floor(pos), years.length - 2), t = pos - i;
      if (years.length === 1) { i = 0; t = 0; }
      var a = grids[i], b = grids[Math.min(i + 1, grids.length - 1)], d = img.data;
      for (var n = 0; n < cols * rows; n++) {
        var va = a[n] === 255 ? 0 : a[n], vb = b[n] === 255 ? 0 : b[n];
        var share = Math.min(1, (va + (vb - va) * t) / FULL), base = mask[n] ? LAND : OUT, w = mask[n] ? share : share * 0.35;
        d[n * 4] = base[0] + (BUILT[0] - base[0]) * w;
        d[n * 4 + 1] = base[1] + (BUILT[1] - base[1]) * w;
        d[n * 4 + 2] = base[2] + (BUILT[2] - base[2]) * w;
        d[n * 4 + 3] = 255;
      }
      sctx.putImageData(img, 0, 0);
      ctx.imageSmoothingEnabled = true;
      ctx.clearRect(0, 0, CW, CH);
      ctx.drawImage(small, 0, 0, CW, CH);
      ctx.lineJoin = "round";
      ctx.strokeStyle = "rgba(230, 238, 234, .16)"; ctx.lineWidth = 1; ctx.stroke(towns);
      ctx.strokeStyle = "rgba(230, 238, 234, .85)"; ctx.lineWidth = 2; ctx.stroke(outlinePath);
    }

    var rail = $("yearRail"), buttons = [];
    var B = built && built.length ? built : FALLBACK.built;
    function figureAt(pos) {
      var i = Math.min(Math.floor(pos), B.length - 2), t = pos - i;
      return [B[i][1] + (B[i + 1][1] - B[i][1]) * t, B[i][2] + (B[i + 1][2] - B[i][2]) * t];
    }
    var section = $("city"), P0 = 0.06, P1 = 0.9;
    function goYear(i) {
      var p = P0 + (P1 - P0) * i / (years.length - 1);
      var top = section.getBoundingClientRect().top + scrollY;
      scrollTo({ top: top + p * (section.offsetHeight - innerHeight), behavior: reduce ? "auto" : "smooth" });
    }
    // For presenting: inside this chapter the arrow keys step through the ten maps first.
    cityStep = function (dir) {
      var r = section.getBoundingClientRect();
      if (r.top > 2 || r.bottom < innerHeight - 2 || last < 0) return false;
      var next = dir > 0 ? Math.floor(last + 0.01) + 1 : Math.ceil(last - 0.01) - 1;
      if (next < 0 || next > years.length - 1) return false;
      goYear(next);
      return true;
    };
    years.forEach(function (y, i) {
      var li = document.createElement("li"), btn = document.createElement("button");
      btn.type = "button"; btn.textContent = y;
      btn.addEventListener("click", function () { goYear(i); });
      li.appendChild(btn); rail.appendChild(li); buttons.push(btn);
    });

    var last = -1;
    function frame() {
      var p = parseFloat(section.style.getPropertyValue("--sc-p"));
      if (isNaN(p)) p = 0;
      var pos = Math.max(0, Math.min(1, (p - P0) / (P1 - P0))) * (years.length - 1);
      pos = Math.round(pos * 40) / 40;                         // 40 steps between maps is smooth enough
      if (pos !== last) {
        last = pos;
        paint(pos);
        var f = figureAt(pos), near = Math.round(pos);
        $("cityYear").textContent = Math.round(years[0] + pos * (years[1] - years[0]));
        $("cityKm").textContent = f[0].toFixed(1);
        $("cityPct").textContent = f[1].toFixed(1);
        buttons.forEach(function (b, k) { if (k === near) b.setAttribute("aria-current", "true"); else b.removeAttribute("aria-current"); });
      }
      requestAnimationFrame(frame);
    }
    if (years.length) requestAnimationFrame(frame);
  }

  /* ------------------------------------------------------- chapter 3: rain */
  function drawRain(values) {
    var svg = $("rainSvg"), W = 640, H = 320, left = 8, bottom = 280, top = 30, max = 400;
    var bw = (W - left) / 12;
    [100, 200, 300, 400].forEach(function (v) {
      var y = bottom - (bottom - top) * v / max;
      el("line", { x1: left, x2: W, y1: y, y2: y, "class": "gridline" }, svg);
      text(svg, W, y - 5, v + " mm", "axis-label", "end");
    });
    values.forEach(function (v, i) {
      var h = (bottom - top) * v / max, x = left + i * bw + bw * 0.18;
      el("rect", { x: x, y: bottom - h, width: bw * 0.64, height: h, rx: 3, "class": "bar-rain" + (i >= 5 && i <= 7 ? " wet" : "") }, svg);
      text(svg, x + bw * 0.32, bottom + 22, MONTHS[i], "axis-label");
      if (i >= 5 && i <= 7) text(svg, x + bw * 0.32, bottom - h - 8, Math.round(v), "value-label");
    });
  }

  /* ------------------------------------------------------ chapter 4: river */
  function rising(svg) {
    if (reduce || !("IntersectionObserver" in window)) { svg.classList.add("risen"); return; }
    var io = new IntersectionObserver(function (es) {
      es.forEach(function (e) { if (e.isIntersecting) { svg.classList.add("risen"); io.disconnect(); } });
    }, { threshold: 0.35 });
    io.observe(svg);
  }
  function drawPair(rain, flow) {
    var svg = $("pairSvg"), W = 640, bottom = 262, top = 14, bw = W / 12;
    var rmax = Math.max.apply(null, rain), fmax = Math.max.apply(null, flow);
    el("line", { x1: 0, x2: W, y1: bottom, y2: bottom, "class": "gridline" }, svg);
    rain.forEach(function (v, i) {
      var x = i * bw + bw * 0.14, hr = (bottom - top) * v / rmax, hf = (bottom - top) * flow[i] / fmax;
      var a = el("rect", { x: x, y: bottom - hr, width: bw * 0.34, height: hr, rx: 2, "class": "bar-p-rain rise" }, svg);
      var b = el("rect", { x: x + bw * 0.38, y: bottom - hf, width: bw * 0.34, height: hf, rx: 2, "class": "bar-p-flow rise" }, svg);
      a.style.transitionDelay = b.style.transitionDelay = (i * 45) + "ms";
      text(svg, x + bw * 0.36, bottom + 24, MONTHS[i], "axis-label");
    });
    rising(svg);
  }
  function drawFloods(s) {
    var svg = $("floodSvg"), W = 320, bottom = 262, top = 30, max = Math.max.apply(null, s.values) * 1.05, bw = W / s.values.length;
    el("line", { x1: 0, x2: W, y1: bottom, y2: bottom, "class": "gridline" }, svg);
    s.values.forEach(function (v, i) {
      var h = Math.max(2, (bottom - top) * v / max), x = i * bw + bw * 0.2;
      var r = el("rect", { x: x, y: bottom - h, width: bw * 0.6, height: h, rx: 2, "class": "bar-flood rise" }, svg);
      r.style.transitionDelay = (i * 70) + "ms";
      text(svg, x + bw * 0.3, bottom - h - 8, Math.round(v), "value-label");
      text(svg, x + bw * 0.3, bottom + 24, s.labels[i], "axis-label");
    });
    rising(svg);
  }

  /* ---------------------------------------------- chapter 6: groundwater */
  function logScale(min, max, from, to) {
    var a = Math.log10(min), b = Math.log10(max);
    return function (v) { return from + (to - from) * (Math.log10(Math.max(v, min)) - a) / (b - a); };
  }
  function drawAmmonia(wells, limit) {
    var svg = $("ammoniaSvg"), W = 640, left = 150, right = 630, top = 26, rowH = 15;
    wells = wells.slice().sort(function (a, b) { return b.late - a.late; });
    var H = top + wells.length * rowH + 30;
    svg.setAttribute("viewBox", "0 0 " + W + " " + H);
    var x = logScale(0.05, 100, left, right), bottom = top + wells.length * rowH;
    [0.1, 1, 10, 100].forEach(function (v) {
      el("line", { x1: x(v), x2: x(v), y1: top - 6, y2: bottom, "class": "gridline" }, svg);
      text(svg, x(v), bottom + 18, v + " mg/L", "axis-label");
    });
    el("line", { x1: x(limit), x2: x(limit), y1: top - 14, y2: bottom, "class": "limit-line" }, svg);
    text(svg, x(limit) + 6, top - 8, "Limit " + limit + " mg/L", "limit-label", "start");
    wells.forEach(function (w, i) {
      var y = top + i * rowH + rowH / 2;
      text(svg, left - 10, y + 4, w.site + " " + Math.round(w.depth_m) + " m", "row-label", "end");
      el("line", { x1: x(w.early), x2: x(w.late), y1: y, y2: y, "class": "dumb-line" }, svg);
      el("circle", { cx: x(w.early), cy: y, r: 3.6, "class": "dot-early" }, svg);
      el("circle", { cx: x(w.late), cy: y, r: 4.2, "class": "dot-late" }, svg);
    });
  }
  function drawSalt(byYear) {
    var svg = $("saltSvg"), W = 640, bottom = 240, top = 20, bw = W / byYear.length;
    var y = logScale(10, 50000, bottom, top);
    [10, 100, 1000, 10000].forEach(function (v) {
      el("line", { x1: 0, x2: W, y1: y(v), y2: y(v), "class": "gridline" }, svg);
      text(svg, 0, y(v) - 4, v.toLocaleString("en") + " mg/L", "axis-label", "start");
    });
    byYear.forEach(function (d, i) {
      var h = bottom - y(d.median), x = i * bw + bw * 0.18;
      el("rect", { x: x, y: bottom - h, width: bw * 0.64, height: h, rx: 2, "class": "bar-salt" + (d.wells < 10 ? " few" : "") }, svg);
      text(svg, x + bw * 0.32, bottom + 18, "'" + String(d.year).slice(2), "axis-label");
      text(svg, x + bw * 0.32, bottom + 36, d.wells, "row-label");
    });
    text(svg, 0, bottom + 56, "Wells sampled: under 10 shown in red", "row-label", "start");
  }

  /* ------------------------------------------------- presenting with keys */
  var KEYS = { ArrowRight: 1, PageDown: 1, ArrowLeft: -1, PageUp: -1 };
  addEventListener("keydown", function (e) {
    var dir = KEYS[e.key];
    if (!dir || e.altKey || e.ctrlKey || e.metaKey || e.shiftKey) return;
    if (/^(INPUT|TEXTAREA|SELECT)$/.test(e.target.tagName)) return;
    e.preventDefault();
    if (cityStep(dir)) return;
    var tops = parts.map(function (p) { return p.getBoundingClientRect().top; });
    var target = null;
    if (dir > 0) { for (var i = 0; i < tops.length; i++) if (tops[i] > 4) { target = parts[i]; break; } }
    else { for (var j = tops.length - 1; j >= 0; j--) if (tops[j] < -4) { target = parts[j]; break; } }
    if (target) scrollTo({ top: target.getBoundingClientRect().top + scrollY, behavior: reduce ? "auto" : "smooth" });
  });

  Promise.all([load("data/basin_outline.json"), load("data/river_line.json"), load("data/overlays.json"), load("data/basin.json"), load("data/groundwater.json")])
    .then(function (got) {
      var outline = got[0], rivers = got[1], overlays = got[2], basin = got[3], results = basin && basin.results;
      var rain = series(results, "rain_mean_by_calendar_month"), flow = series(results, "q_by_calendar_month");
      var floods = series(results, "flood_reports");
      drawRain(rain ? rain.values : FALLBACK.rain);
      drawPair(rain ? rain.values : FALLBACK.rain, flow ? flow.values : FALLBACK.flow);
      drawFloods(floods || FALLBACK.floods);
      var ground = got[4];
      if (ground) { drawAmmonia(ground.ammonia, 0.25); drawSalt(ground.chloride_by_year); }
      else $("ammoniaSvg").closest("figure").querySelector("figcaption").textContent = "The groundwater chart could not be loaded. Open the dashboard to see the readings.";
      if (outline) drawBasin(outline, rivers);
      if (outline && overlays && overlays.built_up) drawCity(outline, overlays, basin && basin.built_up);
      else $("cityCanvas").closest("figure").querySelector("figcaption").textContent = "The map could not be loaded. Open the dashboard to see it.";
    });
})();

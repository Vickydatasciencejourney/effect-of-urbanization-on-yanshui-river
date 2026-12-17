/* Yanshui dashboard. Everything on screen comes from config.json and the files in data/.
   To change pages, thresholds, colours or terrain settings, edit config.json.
   The data files are made from the research database by dashboard_files.py. */
(function () {
  "use strict";

  var cfg, stations = [], obs = [], terrainGrid = null, riverLine = null, basinLine = null, basin = null, overlays = {};
  var charts = [], cleanup = null, currentPage = null;

  /* ---------- small helpers ---------- */
  function $(sel, root) { return (root || document).querySelector(sel); }
  function el(tag, attrs, html) {
    var n = document.createElement(tag);
    if (attrs) for (var k in attrs) n.setAttribute(k, attrs[k]);
    if (html != null) n.innerHTML = html;
    return n;
  }
  function esc(s) { return String(s == null ? "" : s).replace(/[&<>"]/g, function (c) { return { "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;" }[c]; }); }
  function cssVar(v) { return getComputedStyle(document.documentElement).getPropertyValue(v).trim(); }
  function fmt(v, d) { return v == null || isNaN(v) ? "n/a" : Number(v).toLocaleString("en", { maximumFractionDigits: d == null ? 1 : d }); }

  function parseCSV(text) {
    var rows = [], row = [], cur = "", q = false, i, c;
    text = text.replace(/^﻿/, "");
    for (i = 0; i < text.length; i++) {
      c = text[i];
      if (q) {
        if (c === '"') { if (text[i + 1] === '"') { cur += '"'; i++; } else q = false; } else cur += c;
      } else if (c === '"') q = true;
      else if (c === ",") { row.push(cur); cur = ""; }
      else if (c === "\n" || c === "\r") {
        if (c === "\r" && text[i + 1] === "\n") i++;
        row.push(cur); cur = ""; if (row.length > 1 || row[0] !== "") rows.push(row); row = [];
      } else cur += c;
    }
    if (cur !== "" || row.length) { row.push(cur); rows.push(row); }
    var head = rows.shift() || [];
    return rows.map(function (r) { var o = {}; head.forEach(function (h, j) { o[h.trim()] = (r[j] || "").trim(); }); return o; });
  }
  function getText(path) { return fetch(path).then(function (r) { if (!r.ok) throw new Error(path + " (" + r.status + ")"); return r.text(); }); }

  var ICONS = {
    home: '<path d="M3 11l9-7 9 7v9a1 1 0 0 1-1 1h-5v-6H9v6H4a1 1 0 0 1-1-1z"/>',
    mountain: '<path d="M3 20l6-10 4 6 3-4 5 8z"/><circle cx="17" cy="6" r="1.6"/>',
    drop: '<path d="M12 3s6 6.5 6 11a6 6 0 0 1-12 0c0-4.5 6-11 6-11z"/>',
    cloud: '<path d="M7 18a4 4 0 0 1-.5-8A6 6 0 0 1 18 9.5a4.2 4.2 0 0 1-.5 8.5z"/><path d="M9 21l1-2M13 21l1-2"/>',
    check: '<path d="M4 12l5 5L20 6"/>',
    grid: '<path d="M4 4h7v7H4zM13 4h7v7h-7zM4 13h7v7H4zM13 13h7v7h-7z"/>',
    pipe: '<path d="M3 9h12a4 4 0 0 1 4 4v6M3 15h8"/>',
    wave: '<path d="M3 9c3-3 6 3 9 0s6 3 9 0M3 15c3-3 6 3 9 0s6 3 9 0"/>',
    map: '<path d="M9 4L3 6v14l6-2 6 2 6-2V4l-6 2zM9 4v14M15 6v14"/>'
  };
  function icon(name) {
    return '<span class="ico" aria-hidden="true"><svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.8" stroke-linecap="round" stroke-linejoin="round">' + (ICONS[name] || ICONS.grid) + "</svg></span>";
  }

  /* ---------- data helpers ---------- */
  function paramList(group) {
    return Object.keys(cfg.parameters).filter(function (k) { return !group || cfg.parameters[k].group === group; });
  }
  function statusOf(p, v) {
    var r = cfg.parameters[p] && cfg.parameters[p].rule;
    if (!r || v == null || isNaN(v)) return "none";
    if (r.type === "min") return v < r.alert ? "alert" : v < r.caution ? "caution" : "good";
    if (r.type === "max") return v > r.alert ? "alert" : v > r.caution ? "caution" : "good";
    if (r.type === "range") return (v < r.alertLow || v > r.alertHigh) ? "alert" : (v < r.cautionLow || v > r.cautionHigh) ? "caution" : "good";
    return "none";
  }
  /* Doubtful records stay visible but never enter a score, mean or trend. */
  function usable(o) { return !o.qc_flag || o.qc_flag === "ok"; }
  function digits(p) { var d = cfg.parameters[p].digits; return d == null ? 1 : d; }
  function median(a) { if (!a.length) return null; var s = a.slice().sort(function (x, y) { return x - y; }), m = s.length >> 1; return s.length % 2 ? s[m] : (s[m - 1] + s[m]) / 2; }
  /* Occasional samples use the middle value, because a few are extreme. */
  function typical(p, a) { return cfg.parameters[p].yearly ? mean(a) : median(a); }
  function typicalWord(p) { return cfg.parameters[p].yearly ? "Mean" : "Median"; }
  function stationsWith(p) { var has = {}; obs.forEach(function (o) { if (o.param_code === p) has[o.station_id] = 1; }); return stations.filter(function (s) { return has[s.station_id]; }); }
  function eastToWest(a, b) { return (+b.lon) - (+a.lon); }   /* the river runs from east to west */
  var STATUS_LABEL = { good: "Within target", caution: "Caution", alert: "Outside target", none: "No data" };
  function pill(status, text) { return '<span class="pill ' + status + '">' + esc(text || STATUS_LABEL[status]) + "</span>"; }
  function stationById(id) { return stations.filter(function (s) { return s.station_id === id; })[0]; }
  function stationColor(id) {
    var i = stations.map(function (s) { return s.station_id; }).indexOf(id), pal = cfg.stationPalette;
    return pal[(i < 0 ? 0 : i) % pal.length];
  }
  function reachColor(r) { var x = cfg.reaches.filter(function (a) { return a.id === r; })[0]; return x ? x.color : "#888"; }
  function year(o) { return +o.obs_datetime.slice(0, 4); }
  function inPeriod(o, pid) {
    if (!pid || pid === "all") return true;
    var p = cfg.periods.filter(function (x) { return x.id === pid; })[0];
    return p ? year(o) >= p.from && year(o) <= p.to : true;
  }
  function periodCount(pid, params) {
    return obs.filter(function (o) { return inPeriod(o, pid) && (!params || params.indexOf(o.param_code) >= 0); }).length;
  }
  function latestValue(stationId, p) {
    var rows = obs.filter(function (o) { return o.station_id === stationId && o.param_code === p && usable(o); });
    rows.sort(function (a, b) { return a.obs_datetime < b.obs_datetime ? -1 : 1; });
    return rows.length ? rows[rows.length - 1] : null;
  }
  function mean(a) { return a.length ? a.reduce(function (s, x) { return s + x; }, 0) / a.length : null; }

  /* ---------- chart helpers ---------- */
  function killCharts() { charts.forEach(function (c) { c.destroy(); }); charts = []; }
  function chartBase() {
    var ink = cssVar("--ink"), muted = cssVar("--muted"), line = cssVar("--line");
    Chart.defaults.font.family = cssVar("--font-body");
    Chart.defaults.color = muted;
    return { ink: ink, muted: muted, line: line };
  }
  /* Shows a message in place of a chart, and keeps the canvas for the next choice. */
  function chartMessage(id, text) {
    var c = $("#" + id), box = c.parentNode, m = $(".chart-msg", box);
    if (!m) { m = el("p", { class: "small chart-msg", style: "padding:20px" }); box.insertBefore(m, c); }
    m.textContent = text || ""; m.style.display = text ? "" : "none"; c.style.display = text ? "none" : "";
  }
  function makeChart(canvas, config) { var c = new Chart(canvas, config); charts.push(c); return c; }
  function dateTick(v) { var d = new Date(v); return d.toISOString().slice(0, 10); }
  function xDate(label) {
    return { type: "linear", bounds: "data", title: { display: !!label, text: label }, ticks: { maxTicksLimit: 7, maxRotation: 0, callback: function (v) { return dateTick(v).slice(0, 7); } }, grid: { color: cssVar("--line") } };
  }
  function ms(o) { return Date.parse(o.obs_datetime); }

  /* ---------- tables ---------- */
  function makeTable(host, cols, rows, opts) {
    opts = opts || {};
    var sortKey = opts.sortKey || null, dir = opts.dir || 1, q = "";
    host.innerHTML = "";
    if (opts.search) {
      var f = el("div", { class: "field", style: "max-width:260px;margin-bottom:8px" }, '<label>Search</label><input type="search" placeholder="Type to filter">');
      host.appendChild(f);
      $("input", f).addEventListener("input", function (e) { q = e.target.value.toLowerCase(); draw(); });
    }
    var wrap = el("div", { class: "table-wrap" }); host.appendChild(wrap);
    function draw() {
      var data = rows.filter(function (r) { return !q || cols.some(function (c) { return String(r[c.key]).toLowerCase().indexOf(q) >= 0; }); });
      if (sortKey) data = data.slice().sort(function (a, b) {
        var x = a[sortKey], y = b[sortKey];
        if (x === y) return 0;
        return (typeof x === "number" && typeof y === "number" ? x - y : String(x) < String(y) ? -1 : 1) * dir;
      });
      var h = "<table><thead><tr>" + cols.map(function (c) {
        return '<th class="' + (c.num ? "num" : "") + '" data-k="' + c.key + '" tabindex="0">' + esc(c.label) + (sortKey === c.key ? (dir > 0 ? " ▲" : " ▼") : "") + "</th>";
      }).join("") + "</tr></thead><tbody>";
      var total = data.length; data = data.slice(0, 300);   /* long lists would slow the page down */
      h += data.map(function (r) {
        return "<tr>" + cols.map(function (c) {
          var v = c.html ? c.html(r) : esc(c.fmt ? c.fmt(r[c.key]) : r[c.key]);
          return '<td class="' + (c.num ? "num" : "") + '">' + v + "</td>";
        }).join("") + "</tr>";
      }).join("") + "</tbody></table>";
      if (!data.length) h = '<p class="small" style="padding:12px">No rows match.</p>';
      if (total > data.length) h += '<p class="small" style="padding:12px">Showing the first ' + data.length + " of " + fmt(total, 0) + " rows. Use the search or the filters to narrow it down.</p>";
      wrap.innerHTML = h;
      Array.prototype.forEach.call(wrap.querySelectorAll("th"), function (th) {
        function go() { var k = th.getAttribute("data-k"); if (sortKey === k) dir = -dir; else { sortKey = k; dir = 1; } draw(); }
        th.addEventListener("click", go);
        th.addEventListener("keydown", function (e) { if (e.key === "Enter" || e.key === " ") { e.preventDefault(); go(); } });
      });
    }
    draw();
  }

  /* ---------- shell: navigation ---------- */
  function buildNav() {
    $("#brandTitle").textContent = $("#projectTitle").textContent = cfg.app.title;
    var nav = $("#nav"), h = "", soon = false;
    cfg.pages.forEach(function (p) {
      if (p.enabled) {
        h += '<a href="#/' + p.id + '" data-id="' + p.id + '" aria-label="' + esc(p.label) + '">' + icon(p.icon) + '<span class="lbl">' + esc(p.label) + "</span></a>";
      } else {
        if (!soon) { h += '<div class="nav-sep">Soon</div>'; soon = true; }
        h += '<span class="nav-off" tabindex="0" aria-label="' + esc(p.label) + ' (planned)">' + icon(p.icon) + '<span class="lbl">' + esc(p.label) + " (planned)</span></span>";
      }
    });
    nav.innerHTML = h;
    $("#sideFoot").textContent = "";
    var pill = $("#modePill");
    if (cfg.app.dataMode === "demo") { pill.textContent = "Demo data"; pill.title = cfg.app.demoNotice; }
    else { pill.textContent = cfg.app.snapshot ? "Data of " + cfg.app.snapshot : "Live data"; pill.className = "mode-pill live"; }
  }
  function setActive(id) {
    Array.prototype.forEach.call(document.querySelectorAll("#nav a"), function (a) {
      if (a.getAttribute("data-id") === id) a.setAttribute("aria-current", "page"); else a.removeAttribute("aria-current");
    });
  }

  /* ---------- pages ---------- */
  function noticeHTML() {
    return cfg.app.dataMode === "demo" ? '<div class="notice" role="note"><strong>Demo data.</strong><span>' + esc(cfg.app.demoNotice) + "</span></div>" : "";
  }

  var pendingStation = null;
  var SEV = { alert: 3, caution: 2, good: 1, none: 0 };
  function gaugeHTML(pct, colorVar, endText) {
    pct = Math.max(0, Math.min(100, pct));
    return '<div class="gauge" style="--p:' + pct + '%;--c:var(' + colorVar + ')"><div class="ticks"></div><i class="mark"></i>' + (endText ? '<span class="ends">' + esc(endText) + "</span>" : "") + "</div>";
  }
  function scoreCard(label, valueHTML, status, statusColor, pct, endText, sub, iconName) {
    return '<div class="card kpi" style="--c:var(' + statusColor + ')"><span class="k-label">' + esc(label) + "</span>" +
      '<span class="k-value">' + valueHTML + '</span><span class="k-badge">' + icon(iconName) + "</span>" +
      '<span class="k-status" style="color:color-mix(in srgb, var(' + statusColor + ') 55%, var(--ink))">' + esc(status) + "</span>" + gaugeHTML(pct, statusColor, endText) + '<span class="k-sub">' + esc(sub) + "</span></div>";
  }
  function stationWorst(s) {
    var worst = { st: "none", text: "No quality readings yet", when: "", quality: false };
    paramList("quality").forEach(function (p) {
      var lv = latestValue(s.station_id, p); if (!lv) return;
      var st = statusOf(p, +lv.value); worst.quality = true;
      if (SEV[st] > SEV[worst.st] || (st === worst.st && worst.st === "none")) {
        worst = { st: st, text: cfg.parameters[p].label + " " + fmt(+lv.value, digits(p)) + (cfg.parameters[p].unit ? " " + cfg.parameters[p].unit : ""), when: lv.obs_datetime.slice(0, 10), rule: cfg.parameters[p].ruleText, quality: true };
      }
    });
    if (!worst.quality) {   /* rainfall grid points have no water-quality readings */
      var r = latestValue(s.station_id, "RAIN");
      if (r) { worst.text = "Rainfall " + fmt(+r.value, 0) + " mm in the month"; worst.when = r.obs_datetime.slice(0, 7); }
    }
    return worst;
  }

  /* One value per year. A year with missing months is left out, because it would look too low. */
  function yearlyTrend(p) {
    var P = cfg.parameters[p], years = {};
    obs.forEach(function (o) {
      if (o.param_code !== p || !usable(o)) return;
      var y = years[year(o)] = years[year(o)] || {}; (y[o.station_id] = y[o.station_id] || []).push(+o.value);
    });
    return Object.keys(years).map(function (y) {
      var groups = Object.keys(years[y]).map(function (k) { return years[y][k]; });
      if (!P.yearly) return { x: +y, y: median([].concat.apply([], groups)) };
      var full = groups.filter(function (g) { return g.length === 12; }).map(function (g) { return mean(g) * (P.yearly === "total" ? 12 : 1); });
      return { x: +y, y: mean(full) };
    }).filter(function (q) { return q.y != null; }).sort(function (a, b) { return a.x - b.x; });
  }

  function pageOverview(view) {
    var qp = paramList("quality");
    var qObs = obs.filter(function (o) { return qp.indexOf(o.param_code) >= 0 && usable(o); });
    var good = qObs.filter(function (o) { return statusOf(o.param_code, +o.value) === "good"; }).length;
    var pctGood = qObs.length ? Math.round(100 * good / qObs.length) : 0;
    var goodState = pctGood >= 80 ? ["On track", "--good"] : pctGood >= 60 ? ["Watch closely", "--caution"] : ["Needs attention", "--alert"];
    var worst = stations.map(function (s) { return { s: s, w: stationWorst(s) }; });
    var measured = worst.filter(function (x) { return x.w.quality; }).length;
    var nAlert = worst.filter(function (x) { return x.w.st === "alert"; }).length;
    var suspect = obs.filter(function (o) { return o.qc_flag && o.qc_flag !== "ok"; }).length;
    var periodsWith = cfg.periods.filter(function (p) { return periodCount(p.id) > 0; }).length;
    var dimsLoaded = cfg.dimensions.filter(function (d) {
      var ps = Object.keys(cfg.paramDimension).filter(function (k) { return cfg.paramDimension[k] === d.id; });
      return ps.length && periodCount(null, ps) > 0;
    });
    var demo = cfg.app.dataMode === "demo";

    var h = noticeHTML();
    h += '<div class="grid g4">' +
      scoreCard("Within-target score", pctGood + "<small>%</small>", goodState[0], goodState[1], pctGood, qObs.length + " readings", (demo ? "Demo. " : "") + "Share of groundwater and river readings that meet their limits", "check") +
      scoreCard("Stations outside target", nAlert + "<small> of " + measured + "</small>", nAlert ? "Latest reading breaches a target" : "None right now", nAlert ? "--alert" : "--good", measured ? 100 * nAlert / measured : 0, measured + " stations", "Worst latest quality reading at each station", "drop") +
      scoreCard("Suspect readings", suspect + "<small> flagged</small>", suspect ? "Review before use" : "All clear", suspect ? "--caution" : "--good", obs.length ? 100 * suspect / obs.length : 0, obs.length + " rows", "Kept and flagged, left out of every score and mean", "wave") +
      scoreCard("Study periods covered", periodsWith + "<small> of " + cfg.periods.length + "</small>", periodsWith < cfg.periods.length ? "Some periods still empty" : "Full coverage", periodsWith < cfg.periods.length ? "--caution" : "--good", 100 * periodsWith / cfg.periods.length, cfg.periods.length + " periods", cfg.periods[0].label + " to " + cfg.periods[cfg.periods.length - 1].label, "grid") +
      "</div>";

    h += '<div class="row2">' +
      '<div class="card"><div class="card-head"><h2>Where is the Yanshui River?</h2><a href="#/terrain">Open terrain map →</a></div><div id="earth"></div><div class="chips" id="mapChips" style="margin-top:12px"></div></div>' +
      '<div class="card"><div class="card-head"><h2>Readings against targets</h2><p>Latest 12 per station</p></div><div id="dots"></div><div class="chips" style="margin-top:10px"><span class="chip" style="--c:var(--good)"><i></i>Within</span><span class="chip" style="--c:var(--caution)"><i></i>Caution</span><span class="chip" style="--c:var(--alert)"><i></i>Outside</span><span class="chip"><i></i>None</span></div></div>' +
      '<div class="card"><div class="card-head"><h2>Basin trend</h2><div class="field" style="min-width:130px"><label for="ovParam" class="sr">Parameter</label><select id="ovParam">' + Object.keys(cfg.parameters).map(function (p) { return '<option value="' + p + '">' + esc(cfg.parameters[p].label) + "</option>"; }).join("") + '</select></div></div><div class="chart-box"><canvas id="ovTrend" role="img" aria-label="Mean of the selected parameter across stations over time"></canvas></div><div class="insight" id="ovInsight"></div></div></div>';

    h += '<div class="row3"><div class="card"><div class="card-head"><h2>Station watchlist</h2><div class="field" style="min-width:200px"><label for="wSearch" class="sr">Search stations</label><input type="search" id="wSearch" placeholder="Search stations"></div></div><div class="watch" id="watch"></div></div>' +
      '<div class="card"><div class="card-head"><h2>Data readiness</h2><a href="#/status">Data status →</a></div><div class="ring-wrap"><div class="ring" id="ring"></div><div class="ready-list" id="ready"></div></div><p class="small" style="margin-top:12px" id="planned"></p></div></div>';

    h += '<div class="card"><div class="card-head"><h2>Coverage by period</h2><p>What is loaded for each study period</p></div><div id="matrix" class="matrix"></div></div>';
    h += '<div class="grid g2"><div class="card"><div class="card-head"><h2>Confounders to account for</h2><p>They can mimic or hide an urbanisation signal</p></div><div id="conf" class="grid" style="grid-template-columns:repeat(auto-fit,minmax(200px,1fr))"></div></div>' +
      '<div class="card"><div class="card-head"><h2>Basin facts</h2><p>From the cleaned data</p></div><div id="facts"></div></div></div>';
    view.innerHTML = h;

    drawEarth($("#earth"));
    $("#mapChips").innerHTML = cfg.reaches.map(function (r) {
      return '<span class="chip" style="--c:' + r.color + '"><i></i>' + esc(r.label) + ", " + stations.filter(function (s) { return s.reach === r.id; }).length + " stations</span>";
    }).join("");

    /* dot matrix */
    var ROWS = 12, dm = "";
    qp.filter(function (p) { return cfg.parameters[p].dots; }).forEach(function (p) {
      dm += '<div class="dm-group"><div class="dm-cols">';
      stationsWith(p).sort(eastToWest).forEach(function (s) {
        var rows = obs.filter(function (o) { return o.station_id === s.station_id && o.param_code === p && usable(o); }).sort(function (a, b) { return ms(a) - ms(b); }).slice(-ROWS);
        var dots = "";
        for (var i = 0; i < ROWS; i++) {
          var o = rows[i];
          dots += o ? '<i class="' + statusOf(p, +o.value) + '" title="' + esc(s.station_id + " " + p + " " + o.obs_datetime.slice(0, 10) + ": " + o.value + " " + o.unit) + '"></i>' : "<i></i>";
        }
        dm += '<div class="dm-col">' + dots + "</div>";
      });
      dm += '</div><div class="dm-label">' + esc(cfg.parameters[p].label) + "</div></div>";
    });
    $("#dots").innerHTML = '<div class="dm">' + dm + "</div><p class=\"small\">Columns run from east to west. Newest reading is at the top of each column.</p>";

    /* trend */
    function drawTrend() {
      killCharts();
      if (typeof Chart === "undefined") { chartMessage("ovTrend", "The chart library did not load, so charts are unavailable. Reload the page to try again."); return; }
      var cb = chartBase(), p = $("#ovParam").value, P = cfg.parameters[p], t = yearlyTrend(p), saved = basin.results[P.result];
      if (!t.length) { chartMessage("ovTrend", "Insufficient data available."); $("#ovInsight").textContent = ""; return; }
      chartMessage("ovTrend", "");
      makeChart($("#ovTrend"), {
        type: "line", data: { datasets: [{ label: P.label, data: t, borderColor: cssVar("--alert"), backgroundColor: "rgba(210,69,63,.10)", fill: true, tension: 0, borderWidth: 2, pointRadius: t.length > 30 ? 1.5 : 3 }] },
        options: { responsive: true, maintainAspectRatio: false, scales: { x: { type: "linear", ticks: { maxTicksLimit: 7, callback: function (v) { return Number.isInteger(v) ? String(v) : ""; } }, grid: { color: cb.line } }, y: { title: { display: true, text: P.unit || P.label }, grid: { color: cb.line } } },
          plugins: { legend: { display: false }, tooltip: { callbacks: { title: function (i) { return String(i[0].parsed.x); }, label: function (i) { return fmt(i.parsed.y, digits(p)) + " " + P.unit; } } } } }
      });
      var how = { total: "Total per year, mean of all stations", average: "Mean per year" }[P.yearly] || "Middle value of the samples in each year";
      var text = !saved ? "No trend test has been run for this parameter." : saved.insufficient ? "Trend: insufficient data available. " + saved.insufficient : (saved.value != null ? saved.title + ": " + fmt(saved.value, Math.abs(saved.value) < 1 ? 2 : 1) + " " + saved.unit + ". " : "") + saved.finding;
      if (P.trendNote) text += " " + P.trendNote;
      $("#ovInsight").innerHTML = esc(text) + "<small>" + esc(how + ", " + t[0].x + " to " + t[t.length - 1].x + ". " + P.ruleText + ".") + "</small>";
    }
    $("#ovParam").value = "RAIN";
    $("#ovParam").addEventListener("change", drawTrend);
    drawTrend();

    /* watchlist */
    var ordered = worst.slice().sort(function (a, b) { return SEV[b.w.st] - SEV[a.w.st] || (+b.s.elevation_m) - (+a.s.elevation_m); });
    function drawWatch(q) {
      var host = $("#watch"); host.innerHTML = "";
      ordered.filter(function (x) { return !q || (x.s.station_id + " " + x.s.station_name + " " + x.s.district + " " + x.s.reach).toLowerCase().indexOf(q) >= 0; }).forEach(function (x) {
        var col = reachColor(x.s.reach);
        var b = el("button", { class: "w-row", type: "button" },
          '<span class="w-ico" style="--c:' + col + '">' + esc(/^[A-Z]{2}-/.test(x.s.station_id) ? x.s.station_id.replace("-", "") : "新市") + "</span>" +
          '<span><div class="w-name">' + esc(x.s.station_name) + '</div><div class="w-sub">' + esc(x.s.reach + " · " + x.s.district + " · " + x.w.text) + "</div></span>" +
          pill(x.w.st, x.w.quality ? null : "No target") + '<span class="w-when">' + esc(x.w.when) + "</span>");
        b.addEventListener("click", function () { pendingStation = x.s.station_id; location.hash = "#/terrain"; });
        host.appendChild(b);
      });
      if (!host.children.length) host.innerHTML = '<p class="small">No stations match.</p>';
    }
    $("#wSearch").addEventListener("input", function (e) { drawWatch(e.target.value.toLowerCase()); });
    drawWatch("");

    /* readiness ring */
    var rp = Math.round(100 * dimsLoaded.length / cfg.dimensions.length), C = 2 * Math.PI * 50;
    $("#ring").innerHTML = '<svg viewBox="0 0 120 120"><circle cx="60" cy="60" r="50" fill="none" stroke="var(--frame)" stroke-width="12"/><circle cx="60" cy="60" r="50" fill="none" stroke="var(--accent)" stroke-width="12" stroke-linecap="round" stroke-dasharray="' + (C * rp / 100) + " " + C + '"/></svg><div class="rv">' + rp + "%</div>";
    $("#ready").innerHTML = cfg.dimensions.map(function (d) {
      var on = dimsLoaded.indexOf(d) >= 0;
      return "<div><span>" + esc(d.label) + "</span>" + (on ? pill(d.partial ? "caution" : "good", d.partial ? "Partly loaded" : "Loaded") : pill("none", d.note || "Not loaded")) + "</div>";
    }).join("");
    var planned = cfg.pages.filter(function (p) { return !p.enabled; });
    $("#planned").textContent = planned.length ? "Planned pages: " + planned.map(function (p) { return p.label; }).join(", ") + "." : "";

    /* coverage matrix */
    var m = '<div class="m-row"><div class="m-head"></div>' + cfg.periods.map(function (p) { return '<div class="m-head">' + p.id + "<br>" + esc(p.label) + "</div>"; }).join("") + "</div>";
    cfg.dimensions.forEach(function (d) {
      var ps = Object.keys(cfg.paramDimension).filter(function (k) { return cfg.paramDimension[k] === d.id; });
      m += '<div class="m-row"><div class="m-name">' + esc(d.label) + "</div>" + cfg.periods.map(function (p) {
        var n = ps.length ? periodCount(p.id, ps) : 0;
        if (!n) return '<div class="m-cell none">' + esc(d.note || "No data") + "</div>";
        return '<div class="m-cell ' + (demo ? "demo" : "real") + '">' + (demo ? "Demo " : "") + fmt(n, 0) + " rows</div>";
      }).join("") + "</div>";
    });
    $("#matrix").innerHTML = m;
    $("#conf").innerHTML = cfg.confounders.map(function (c) {
      var st = c.status === "none" ? "none" : "good";
      return '<div class="navcard"><div style="display:flex;justify-content:space-between;gap:8px"><h3>' + esc(c.name) + "</h3>" + pill(st, c.status === "none" ? "Not loaded" : "Loaded") + "</div><p>" + esc(c.note) + "</p></div>";
    }).join("");
    $("#facts").innerHTML = cfg.facts.map(function (f) {
      return '<div style="padding:8px 0;border-bottom:1px solid var(--line)"><div class="small">' + esc(f.label) + '</div><div style="font-family:var(--font-head);font-size:19px">' + esc(f.value) + '</div><div class="small">' + esc(f.note) + "</div></div>";
    }).join("");
  }
  function kpi(label, value, sub) {
    return '<div class="card kpi"><span class="k-label">' + esc(label) + '</span><span class="k-value">' + esc(value) + '</span><span class="k-sub" style="margin-top:2px">' + esc(sub) + "</span></div>";
  }

  /* ----- water quality ----- */
  function pageQuality(view) {
    var params = paramList("quality");
    var h = noticeHTML() +
      '<div class="card"><div class="bar">' +
      '<div class="field"><label for="qParam">Parameter</label><select id="qParam">' + params.map(function (p) { return '<option value="' + p + '">' + esc(cfg.parameters[p].label + (cfg.parameters[p].unit ? " (" + cfg.parameters[p].unit + ")" : "")) + "</option>"; }).join("") + "</select></div>" +
      '<div class="field"><label for="qPeriod">Period</label><select id="qPeriod"><option value="all">All periods</option>' + cfg.periods.map(function (p) { return '<option value="' + p.id + '">' + p.id + " " + esc(p.label) + (periodCount(p.id) ? "" : " (no data)") + "</option>"; }).join("") + "</select></div>" +
      '<div class="field"><label for="qReach">Reach</label><select id="qReach"><option value="all">All reaches</option>' + cfg.reaches.map(function (r) { return '<option value="' + r.id + '">' + esc(r.label) + "</option>"; }).join("") + "</select></div>" +
      '</div><p class="small" id="qRule" style="margin-top:8px"></p></div>' +
      '<div class="grid g4" id="qKpi"></div>' +
      '<div class="split"><div class="card"><div class="card-head"><h2 id="qT1">Trend</h2><p>Each line is a station. Red diamonds are flagged suspect and left out of the figures.</p></div><div class="chart-box tall"><canvas id="qLine" role="img" aria-label="Line chart of the selected parameter over time by station"></canvas></div></div>' +
      '<div class="card"><div class="card-head"><h2>Upstream to downstream</h2><p>Median by station, from east to west</p></div><div class="chart-box tall"><canvas id="qBar" role="img" aria-label="Bar chart of median value by station from upstream to downstream"></canvas></div></div></div>' +
      '<div class="card"><div class="card-head"><h2>Data inspector</h2><p>Click a column to sort</p></div><div id="qTable"></div></div>';
    view.innerHTML = h;

    function draw() {
      killCharts();
      var cb = chartBase();
      var p = $("#qParam").value, per = $("#qPeriod").value, reach = $("#qReach").value, P = cfg.parameters[p];
      var rows = obs.filter(function (o) {
        var s = stationById(o.station_id);
        return o.param_code === p && inPeriod(o, per) && (reach === "all" || (s && s.reach === reach));
      });
      $("#qRule").textContent = P.ruleText + ". " + cfg.ruleNote;
      $("#qT1").textContent = P.label + " over time";
      var okRows = rows.filter(usable), vals = okRows.map(function (o) { return +o.value; });
      var meet = okRows.filter(function (o) { return statusOf(p, +o.value) === "good"; }).length;
      var sus = rows.filter(function (o) { return o.qc_flag && o.qc_flag !== "ok"; }).length;
      $("#qKpi").innerHTML = kpi("Readings", rows.length, per === "all" ? "All periods" : per) +
        kpi("Median", vals.length ? fmt(median(vals), digits(p)) + " " + P.unit : "n/a", "Half of the readings are above this") +
        kpi("Within target", vals.length ? Math.round(100 * meet / vals.length) + "%" : "n/a", P.ruleText) +
        kpi("Flagged suspect", sus, "Left out of the median and score");

      if (!rows.length) {
        ["qLine", "qBar"].forEach(function (id) { chartMessage(id, "Insufficient data available for this selection."); });
        makeTable($("#qTable"), [], []); $("#qTable").innerHTML = "";
        return;
      }
      ["qLine", "qBar"].forEach(function (id) { chartMessage(id, ""); });
      var byStation = {};
      rows.forEach(function (o) { (byStation[o.station_id] = byStation[o.station_id] || []).push(o); });
      var ids = Object.keys(byStation).sort(function (a, b) { return eastToWest(stationById(a), stationById(b)); });
      var xs = rows.map(ms), xmin = Math.min.apply(null, xs), xmax = Math.max.apply(null, xs);
      var ds = ids.map(function (id) {
        /* Wells of different depth are sampled on the same day: show their middle value. */
        var days = {};
        byStation[id].forEach(function (o) { (days[o.obs_datetime] = days[o.obs_datetime] || []).push(o); });
        var arr = Object.keys(days).sort().map(function (d) {
          var good = days[d].filter(usable), use = good.length ? good : days[d];
          return { obs_datetime: d, value: median(use.map(function (o) { return +o.value; })), qc_flag: good.length ? "ok" : "suspect" };
        });
        var col = stationColor(id);
        return {
          label: id, data: arr.map(function (o) { return { x: ms(o), y: +o.value }; }), borderColor: col, backgroundColor: col, tension: 0, borderWidth: 2,
          pointRadius: arr.map(function (o) { return o.qc_flag !== "ok" ? 6 : 3; }),
          pointStyle: arr.map(function (o) { return o.qc_flag !== "ok" ? "rectRot" : "circle"; }),
          pointBackgroundColor: arr.map(function (o) { return o.qc_flag !== "ok" ? cssVar("--alert") : col; })
        };
      });
      var r = P.rule, lines = [];
      if (r.type === "min") lines.push(r.alert); else if (r.type === "max") lines.push(r.alert); else { lines.push(r.alertLow); lines.push(r.alertHigh); }
      lines.forEach(function (y) {
        ds.push({ label: "Target " + y, data: [{ x: xmin, y: y }, { x: xmax, y: y }], borderColor: cssVar("--alert"), borderDash: [6, 5], borderWidth: 1.5, pointRadius: 0, fill: false });
      });
      makeChart($("#qLine"), {
        type: "line", data: { datasets: ds },
        options: { responsive: true, maintainAspectRatio: false, interaction: { mode: "nearest", intersect: false },
          scales: { x: xDate(), y: { title: { display: true, text: P.unit || P.label }, grid: { color: cb.line } } },
          plugins: { legend: { labels: { usePointStyle: true, filter: function (i) { return i.text.indexOf("Target") !== 0; } } } } }
      });
      var means = ids.map(function (id) { return median(byStation[id].filter(usable).map(function (o) { return +o.value; })); });
      makeChart($("#qBar"), {
        type: "bar",
        data: { labels: ids, datasets: [{ label: "Median " + P.label, data: means, backgroundColor: means.map(function (m) { var s = statusOf(p, m); return s === "good" ? cssVar("--good") : s === "caution" ? cssVar("--caution") : cssVar("--alert"); }), borderRadius: 4 }] },
        options: { responsive: true, maintainAspectRatio: false, scales: { y: { title: { display: true, text: P.unit || P.label }, grid: { color: cb.line }, beginAtZero: p !== "GW_PH" }, x: { grid: { display: false } } }, plugins: { legend: { display: false } } }
      });
      var trows = rows.slice().sort(function (a, b) { return ms(b) - ms(a); }).map(function (o) {
        var s = stationById(o.station_id);
        return { station: o.station_id, name: s ? s.station_name : "", date: o.obs_datetime.slice(0, 10), value: +o.value, unit: o.unit, qc: o.qc_flag, status: statusOf(p, +o.value) };
      });
      makeTable($("#qTable"), [
        { key: "station", label: "Station" }, { key: "name", label: "Name" }, { key: "date", label: "Date" },
        { key: "value", label: "Value", num: true }, { key: "unit", label: "Unit" },
        { key: "qc", label: "QC flag", html: function (r) { return r.qc === "ok" ? "ok" : pill("alert", r.qc); } },
        { key: "status", label: "Against target", html: function (r) { return pill(r.status); } }
      ], trows, { search: true, sortKey: "date", dir: -1 });
    }
    ["qParam", "qPeriod", "qReach"].forEach(function (id) { $("#" + id).addEventListener("change", draw); });
    draw();
  }

  /* ----- rainfall and flow ----- */
  function pageHydro(view) {
    var rainPlaces = stationsWith("RAIN"), link = basin.results.rain_q_link;
    var h = noticeHTML() +
      '<div class="card"><div class="bar"><div class="field"><label for="hStation">Rainfall at</label><select id="hStation"><option value="basin">Basin average</option>' +
      rainPlaces.map(function (s) { return '<option value="' + s.station_id + '">' + esc(s.station_id + " " + s.station_name) + "</option>"; }).join("") + "</select></div>" +
      '<div class="field"><label for="hPeriod">Period</label><select id="hPeriod"><option value="all">All periods</option>' + cfg.periods.map(function (p) { return '<option value="' + p.id + '">' + p.id + " " + esc(p.label) + "</option>"; }).join("") + "</select></div></div></div>" +
      '<div class="grid g2">' +
      '<div class="card"><div class="card-head"><h2>Rainfall and discharge</h2><p id="hSub"></p></div><div class="chart-box tall"><canvas id="hMain" role="img" aria-label="Monthly rainfall bars and discharge line over time"></canvas></div></div>' +
      '<div class="card"><div class="card-head"><h2>Rainfall against suspended solids</h2><p>One point per river sample</p></div><div class="chart-box tall"><canvas id="hScatter" role="img" aria-label="Scatter of monthly rainfall against suspended solids"></canvas></div></div></div>' +
      '<div class="card"><p class="small">' + esc((link && link.finding ? link.finding + " " : "") + "Discharge is measured only at the 新市 gauge, which covers the upper 146 km². Gaps are months with a missing day. Rainfall and typhoons are confounders in this study, so keep them next to every quality trend.") + "</p></div>";
    view.innerHTML = h;
    var sel = $("#hStation"), per = $("#hPeriod");
    function draw() {
      killCharts();
      var cb = chartBase(), id = sel.value, pid = per.value;
      var rain = id === "basin"
        ? basin.rain.map(function (q) { return { obs_datetime: q[0] + "-" + (q[1] < 10 ? "0" : "") + q[1] + "-01T00:00:00+08:00", value: q[2] }; })
        : obs.filter(function (o) { return o.station_id === id && o.param_code === "RAIN"; });
      var flow = obs.filter(function (o) { return o.param_code === "FLOW" && inPeriod(o, pid); });
      var ss = obs.filter(function (o) { return o.param_code === "SS" && usable(o) && inPeriod(o, pid); });
      var first = flow.length ? Math.min.apply(null, flow.map(year)) : 0, last = flow.length ? Math.max.apply(null, flow.map(year)) : 9999;
      var shown = rain.filter(function (o) { return inPeriod(o, pid) && (pid !== "all" || (year(o) >= first && year(o) <= last)); });
      var byMonth = {}; flow.forEach(function (o) { byMonth[o.obs_datetime.slice(0, 7)] = +o.value; });
      $("#hSub").textContent = "Monthly. Rain: " + sel.selectedOptions[0].textContent + ". Discharge: 新市 gauge";
      makeChart($("#hMain"), {
        type: "bar",
        data: { datasets: [
          { type: "line", label: "Discharge (m³/s)", data: shown.map(function (o) { var v = byMonth[o.obs_datetime.slice(0, 7)]; return { x: ms(o), y: v == null ? null : v }; }), borderColor: cssVar("--caution"), backgroundColor: cssVar("--caution"), yAxisID: "y1", tension: 0, borderWidth: 2, pointRadius: shown.length > 80 ? 0 : 3 },
          { type: "bar", label: "Rainfall (mm)", data: shown.map(function (o) { return { x: ms(o), y: +o.value }; }), backgroundColor: cssVar("--accent"), yAxisID: "y", barThickness: shown.length > 80 ? 2 : 7, borderRadius: shown.length > 80 ? 0 : 3 }
        ] },
        options: { responsive: true, maintainAspectRatio: false, interaction: { mode: "index", intersect: false },
          scales: { x: xDate(), y: { position: "left", title: { display: true, text: "Rainfall (mm)" }, grid: { color: cb.line } }, y1: { position: "right", beginAtZero: true, title: { display: true, text: "Discharge (m³/s)" }, grid: { drawOnChartArea: false } } },
          plugins: { tooltip: { callbacks: { title: function (i) { return dateTick(i[0].parsed.x).slice(0, 7); } } } } }
      });
      var rm = {}; rain.forEach(function (o) { rm[o.obs_datetime.slice(0, 7)] = +o.value; });
      makeChart($("#hScatter"), {
        type: "scatter",
        data: { datasets: [{ label: "River sample at 新市", data: ss.filter(function (o) { return rm[o.obs_datetime.slice(0, 7)] != null; }).map(function (o) { return { x: rm[o.obs_datetime.slice(0, 7)], y: +o.value }; }), backgroundColor: reachColor("Midstream"), pointRadius: 3.5 }] },
        options: { responsive: true, maintainAspectRatio: false, scales: { x: { title: { display: true, text: "Rainfall in that month (mm)" }, grid: { color: cb.line } }, y: { type: "logarithmic", title: { display: true, text: "Suspended solids (mg/L), log scale" }, grid: { color: cb.line } } } }
      });
    }
    sel.addEventListener("change", draw); per.addEventListener("change", draw);
    draw();
  }

  /* ----- land use ----- */
  function findingCard(key) {
    var x = basin.results[key]; if (!x) return "";
    return '<div class="navcard"><h3>' + esc(x.title) + "</h3><p>" + esc(x.insufficient ? "Insufficient data available. " + x.insufficient : x.finding) + '</p><p class="small">' + esc(x.limitations) + "</p></div>";
  }
  function barOptions(unit) {
    return { responsive: true, maintainAspectRatio: false, scales: { y: { beginAtZero: true, title: { display: true, text: unit }, grid: { color: cssVar("--line") } }, x: { grid: { display: false } } }, plugins: { legend: { display: false } } };
  }
  /* What the township chart can show. Each value is worked out from one row of basin.townships. */
  var TOWN = {
    density: { label: "People per km²", unit: "people per km²", d: 0, of: function (q) { return q.people / q.area; } },
    people: { label: "Population", unit: "people", d: 0, of: function (q) { return q.people; } },
    built: { label: "Built-up area", unit: "km²", d: 2, of: function (q) { return q.built; } },
    share: { label: "Built-up share", unit: "% of the township's area in the basin", d: 1, of: function (q) { return 100 * q.built / q.area; } }
  };
  function pageLand(view) {
    var built = basin.built_up, people = basin.people, surveys = [], classes = [];
    basin.land_use.forEach(function (q) { if (surveys.indexOf(q[0]) < 0) surveys.push(q[0]); if (classes.indexOf(q[1]) < 0) classes.push(q[1]); });
    if (!built.length || !people.length) { view.innerHTML = '<div class="card"><p class="small">Insufficient data available.</p></div>'; return; }
    var years = built.map(function (q) { return q[0]; }), lastYear = years[years.length - 1];
    var towns = basin.townships.map(function (q) { return { zh: q[0], en: q[1], year: q[2], area: q[3], built: q[4], people: q[5] }; });
    function options(chosen) { return years.map(function (y) { return "<option" + (y === chosen ? " selected" : "") + ">" + y + "</option>"; }).join(""); }
    view.innerHTML = '<div class="card"><div class="bar"><div class="field"><label for="lFrom">From year</label><select id="lFrom">' + options(years[0]) + "</select></div>" +
      '<div class="field"><label for="lTo">To year</label><select id="lTo">' + options(lastYear) + "</select></div>" +
      '<div class="field"><label for="lTown">Compare townships by</label><select id="lTown">' + Object.keys(TOWN).map(function (k) { return '<option value="' + k + '">' + esc(TOWN[k].label) + "</option>"; }).join("") + "</select></div></div>" +
      '<p class="small" style="margin-top:8px">The satellite maps exist for every fifth year. There is no figure for the years between.</p></div>' +
      '<div class="grid g4" id="lKpi"></div>' +
      '<div class="grid g2"><div class="card"><div class="card-head"><h2>Built-up area</h2><p>Every 5 years</p></div><div class="chart-box"><canvas id="lBuilt" role="img" aria-label="Built-up area by year"></canvas></div></div>' +
      '<div class="card"><div class="card-head"><h2>Population</h2><p>Every 5 years</p></div><div class="chart-box"><canvas id="lPeople" role="img" aria-label="Population by year"></canvas></div></div></div>' +
      '<div class="card"><div class="card-head"><h2>Townships compared</h2><p id="lTownSub"></p></div><div class="chart-box towns"><canvas id="lTowns" role="img" aria-label="Townships compared between two years"></canvas></div>' +
      '<p class="small" style="margin-top:8px">Only the part of each township inside the basin is counted, so these are not figures for whole townships. Today\'s borders are used for every year.</p></div>' +
      '<div class="card"><div class="card-head"><h2>Township table</h2><p>Click a column to sort</p></div><div id="lTable"></div></div>' +
      '<div class="card"><div class="card-head"><h2>Land use by survey</h2><p>Share of the basin, estimated from district totals. All surveys</p></div><div class="chart-box tall"><canvas id="lUse" role="img" aria-label="Land use share by survey"></canvas></div></div>' +
      '<div class="card"><div class="card-head"><h2>What the data says</h2><p>All years</p></div><div class="grid g3">' + ["built_up", "population", "population_density", "township_built_up_growth", "urban_land"].map(findingCard).join("") + "</div></div>";

    function draw() {
      killCharts(); chartBase();
      var a = Math.min(+$("#lFrom").value, +$("#lTo").value), b = Math.max(+$("#lFrom").value, +$("#lTo").value);
      function at(list, y) { return list.filter(function (q) { return q[0] === y; })[0]; }
      function within(q) { return q[0] >= a && q[0] <= b; }
      function density(y) {
        var part = towns.filter(function (q) { return q.year === y; }), area = part.reduce(function (s, q) { return s + q.area; }, 0);
        return area ? part.reduce(function (s, q) { return s + q.people; }, 0) / area : null;
      }
      var b0 = at(built, a), b1 = at(built, b), p0 = at(people, a), p1 = at(people, b), same = a === b;
      function thousand(q) { return q ? fmt(q[1] / 1000, 0) + " thousand" : "n/a"; }
      $("#lKpi").innerHTML = kpi("Built-up area in " + b, fmt(b1[1], 1) + " km²", fmt(b1[2], 1) + "% of the basin") +
        (same ? kpi("Growth", "n/a", "Choose two different years") : kpi("Growth since " + a, "× " + fmt(b1[1] / b0[1], 2), "From " + fmt(b0[1], 1) + " km². Buildings only")) +
        kpi("People in " + b, thousand(p1), (same ? "" : thousand(p0) + " in " + a + ". ") + "Modelled, not counted") +
        kpi("People per km² in " + b, fmt(density(b), 0), same ? "Average of the whole basin" : fmt(density(a), 0) + " in " + a + ". Average of the whole basin");
      var bs = built.filter(within), ps = people.filter(within);
      makeChart($("#lBuilt"), { type: "bar", data: { labels: bs.map(function (q) { return q[0]; }), datasets: [{ label: "Built-up area (km²)", data: bs.map(function (q) { return q[1]; }), backgroundColor: cssVar("--accent"), borderRadius: 4 }] }, options: barOptions("km²") });
      makeChart($("#lPeople"), { type: "bar", data: { labels: ps.map(function (q) { return q[0]; }), datasets: [{ label: "Thousand people", data: ps.map(function (q) { return q[1] / 1000; }), backgroundColor: cssVar("--caution"), borderRadius: 4 }] }, options: barOptions("thousand people") });

      var M = TOWN[$("#lTown").value], rows = [];
      towns.forEach(function (q) {
        if (q.year !== b || q.en === "Outside Tainan") return;
        var before = towns.filter(function (x) { return x.zh === q.zh && x.year === a; })[0];
        rows.push({ name: q.en + " " + q.zh, area: q.area, b0: before.built, b1: q.built, grew: q.built - before.built, p0: before.people, p1: q.people, dens: q.people / q.area, v0: M.of(before), v1: M.of(q) });
      });
      rows.sort(function (x, y) { return y.v1 - x.v1; });
      $("#lTownSub").textContent = M.label + (same ? ", " + b : ", " + a + " and " + b);
      if (!rows.length) { chartMessage("lTowns", "Insufficient data available."); $("#lTable").innerHTML = '<p class="small">Insufficient data available.</p>'; }
      else {
        var sets = [{ label: String(b), data: rows.map(function (r) { return r.v1; }), backgroundColor: cssVar("--accent"), borderRadius: 3 }];
        if (!same) sets.unshift({ label: String(a), data: rows.map(function (r) { return r.v0; }), backgroundColor: cssVar("--caution"), borderRadius: 3 });
        var opt = barOptions(""); opt.indexAxis = "y";
        opt.scales = { x: { beginAtZero: true, title: { display: true, text: M.unit }, grid: { color: cssVar("--line") } }, y: { grid: { display: false }, ticks: { autoSkip: false } } };
        opt.plugins = { legend: { display: !same }, tooltip: { callbacks: { label: function (i) { return i.dataset.label + ": " + fmt(i.parsed.x, M.d) + " " + M.unit; } } } };
        makeChart($("#lTowns"), { type: "bar", data: { labels: rows.map(function (r) { return r.name; }), datasets: sets }, options: opt });
        var two = function (v) { return fmt(v, 2); }, whole = function (v) { return fmt(v, 0); };
        makeTable($("#lTable"), [{ key: "name", label: "Township" }, { key: "area", label: "Area in basin (km²)", num: true, fmt: two }]
          .concat(same ? [] : [{ key: "b0", label: "Built-up " + a + " (km²)", num: true, fmt: two }])
          .concat([{ key: "b1", label: "Built-up " + b + " (km²)", num: true, fmt: two }])
          .concat(same ? [] : [{ key: "grew", label: "Change (km²)", num: true, fmt: two }, { key: "p0", label: "People " + a, num: true, fmt: whole }])
          .concat([{ key: "p1", label: "People " + b, num: true, fmt: whole }, { key: "dens", label: "People per km² " + b, num: true, fmt: whole }]), rows, { sortKey: "dens", dir: -1 });
      }
      var pal = cfg.stationPalette.concat(["#8a8f98", "#b56576", "#c9ada7"]), use = barOptions("% of the basin");
      use.scales.x.stacked = true; use.scales.y.stacked = true; use.scales.y.max = 100; use.plugins.legend = { display: true, position: "bottom" };
      makeChart($("#lUse"), { type: "bar", data: { labels: surveys, datasets: classes.map(function (c, i) { return { label: c, backgroundColor: pal[i % pal.length], data: surveys.map(function (s) { var q = basin.land_use.filter(function (x) { return x[0] === s && x[1] === c; })[0]; return q ? q[2] : 0; }) }; }) }, options: use });
    }
    ["lFrom", "lTo", "lTown"].forEach(function (id) { $("#" + id).addEventListener("change", draw); });
    draw();
  }

  /* ----- floods and land height ----- */
  function pageFloods(view) {
    var f = basin.floods, e = basin.results.elevation, years = [], kinds = [];
    f.forEach(function (q) { if (years.indexOf(q[0]) < 0) years.push(q[0]); if (kinds.indexOf(q[1]) < 0) kinds.push(q[1]); });
    view.innerHTML = '<div class="grid g2"><div class="card"><div class="card-head"><h2>Places reported as flooded</h2><p>By year and source</p></div><div class="chart-box tall"><canvas id="fRep" role="img" aria-label="Flood reports by year and source"></canvas></div></div>' +
      '<div class="card"><div class="card-head"><h2>Height of the land</h2><p>Share of the basin</p></div><div class="chart-box tall"><canvas id="fLand" role="img" aria-label="Share of the basin in each height range"></canvas></div></div></div>' +
      '<div class="card"><div class="card-head"><h2>What the data says</h2></div><div class="grid g2">' + findingCard("flood_reports") + findingCard("elevation") + "</div></div>";
    chartBase();
    var names = { "EMIC": "Emergency centre (EMIC)", "淹水感測": "Flood sensors (淹水感測)", "新聞媒體": "News (新聞媒體)", "輿情資料": "Social media (輿情資料)", "AI辨識": "AI detection (AI辨識)" };
    var opt = barOptions("places"); opt.scales.x.stacked = opt.scales.y.stacked = true; opt.plugins.legend = { display: true, position: "bottom" };
    if (f.length) makeChart($("#fRep"), { type: "bar", data: { labels: years, datasets: kinds.map(function (k, i) { return { label: names[k] || k, backgroundColor: cfg.stationPalette[(i + 4) % cfg.stationPalette.length], data: years.map(function (y) { var q = f.filter(function (x) { return x[0] === y && x[1] === k; })[0]; return q ? q[2] : 0; }) }; }) }, options: opt });
    else chartMessage("fRep", "Insufficient data available.");
    if (e && e.series) makeChart($("#fLand"), { type: "bar", data: { labels: e.series.labels, datasets: [{ label: "% of the basin", data: e.series.values, backgroundColor: cssVar("--accent"), borderRadius: 4 }] }, options: barOptions("% of the basin") });
    else chartMessage("fLand", "Insufficient data available.");
  }

  /* ----- data status ----- */
  function pageStatus(view) {
    var counts = {};
    obs.forEach(function (o) { var k = o.param_code + "|" + (o.qc_flag || "ok"); counts[k] = (counts[k] || 0) + 1; });
    var qcRows = Object.keys(cfg.parameters).map(function (p) {
      var all = obs.filter(function (o) { return o.param_code === p; }).length;
      return { param: p, label: cfg.parameters[p].label, n: all, ok: counts[p + "|ok"] || 0, flagged: all - (counts[p + "|ok"] || 0), cens: obs.filter(function (o) { return o.param_code === p && o.censored === "1"; }).length || "not recorded" };
    });
    var h = noticeHTML() +
      '<div class="split"><div class="card"><div class="card-head"><h2>Data dimensions</h2><p>What the study needs</p></div><div id="sDim"></div></div>' +
      '<div class="card"><div class="card-head"><h2>Quality flags</h2><p>By parameter</p></div><div id="sQc"></div></div></div>' +
      '<div class="card"><div class="card-head"><h2>How the data gets here</h2><p>Raw files are never changed</p></div><ol class="steps">' +
      "<li>Raw government files stay in <code>research_data/raw</code>. Their fingerprints are checked before every load.</li>" +
      "<li>The cleaning scripts keep missing values missing and flag doubtful ones. See <code>reports/cleaning_report.md</code>.</li>" +
      "<li>Cleaned records and results are stored in <code>processed/yanshui.sqlite</code>.</li>" +
      "<li>" + (cfg.app.snapshot ? "This website is a copy made from that database on " + esc(cfg.app.snapshot) + "." : "This page reads that database each time it opens.") + " Nothing is typed in.</li>" +
      '<li>You can <a href="' + esc(cfg.app.repository) + '">download the cleaned data and the code</a> and use them in your own research.</li></ol></div>' +
      '<div class="card"><div class="card-head"><h2>Cleaning summary</h2><p>Before and after</p></div><div id="sClean"></div></div>' +
      '<div class="card"><div class="card-head"><h2>Station list</h2><p>All are inside the official basin outline</p></div><div id="sStations"></div></div>';
    view.innerHTML = h;
    $("#sDim").innerHTML = '<div class="table-wrap"><table><thead><tr><th class="static">Dimension</th><th class="static">Source</th><th class="static">Status</th></tr></thead><tbody>' + cfg.dimensions.map(function (d) {
      var ps = Object.keys(cfg.paramDimension).filter(function (k) { return cfg.paramDimension[k] === d.id; });
      var n = ps.length ? periodCount(null, ps) : 0;
      return "<tr><td>" + esc(d.label) + "</td><td>" + esc(d.provider) + "</td><td>" + (n ? pill(d.partial ? "caution" : "good", fmt(n, 0) + " rows") : pill("none", d.note || "Not loaded")) + "</td></tr>";
    }).join("") + "</tbody></table></div>";
    makeTable($("#sQc"), [
      { key: "label", label: "Parameter" }, { key: "n", label: "Rows", num: true }, { key: "flagged", label: "Flagged", num: true }, { key: "cens", label: "Below detection", num: true }
    ], qcRows);
    makeTable($("#sClean"), [
      { key: "d", label: "Dataset" }, { key: "raw", label: "Raw rows", num: true }, { key: "used", label: "Rows for the basin", num: true }, { key: "ok", label: "Usable values", num: true }, { key: "miss", label: "Missing", num: true }, { key: "flag", label: "Flagged", num: true }
    ], basin.cleaning.map(function (q) { return { d: q[0], raw: q[1], used: q[2], ok: q[3], miss: q[4], flag: q[5] }; }));
    makeTable($("#sStations"), [
      { key: "station_id", label: "ID" }, { key: "station_name", label: "Name" }, { key: "reach", label: "Reach" }, { key: "district", label: "District" },
      { key: "elevation_m", label: "Elevation (m)", num: true }, { key: "built_up_pct", label: "Built-up within 1 km (%)", num: true }, { key: "in_basin", label: "In basin" }
    ], stations.map(function (s) { return Object.assign({}, s, { elevation_m: +s.elevation_m, built_up_pct: +s.built_up_pct }); }), { sortKey: "elevation_m" });
  }

  /* ----- live 3D Earth on the Overview page ----- */
  var earthView = null;        /* where the reader left the camera, so a theme change does not lose it */
  var earthLibrary = null;     /* the map library is large, so it is fetched only when first needed */
  function loadEarthLibrary() {
    if (!earthLibrary) earthLibrary = new Promise(function (done, failed) {
      document.head.appendChild(el("link", { rel: "stylesheet", href: cfg.earth.style }));
      var s = el("script", { src: cfg.earth.library });
      s.onload = done;
      s.onerror = function () { earthLibrary = null; s.remove(); failed(new Error("no internet")); };
      document.head.appendChild(s);
    });
    return earthLibrary;
  }
  function earthStyle() {
    var E = cfg.earth, src = {
      world: { type: "raster", tiles: [E.world.tiles], tileSize: 256, maxzoom: E.world.maxZoom, attribution: E.world.credit },
      photos: { type: "raster", tiles: [E.photos.tiles], tileSize: 256, minzoom: 7, maxzoom: E.photos.maxZoom, bounds: E.photos.bounds, attribution: E.photos.credit },
      heights: { type: "raster-dem", tiles: [E.heights.tiles], tileSize: 256, maxzoom: E.heights.maxZoom, encoding: "terrarium", attribution: E.heights.credit },
      basin: { type: "geojson", data: basinLine },
      rivers: { type: "geojson", data: riverLine },
      stations: { type: "geojson", data: { type: "FeatureCollection", features: stations.map(function (s) {
        return { type: "Feature", properties: { id: s.station_id, color: reachColor(s.reach) }, geometry: { type: "Point", coordinates: [+s.lon, +s.lat] } };
      }) } }
    };
    return {
      version: 8, projection: { type: "globe" }, sources: src,
      terrain: { source: "heights", exaggeration: E.exaggeration },
      sky: { "atmosphere-blend": ["interpolate", ["linear"], ["zoom"], 0, 1, 5, 1, 8, 0] },
      layers: [
        { id: "sea", type: "background", paint: { "background-color": "#0b1a33" } },
        { id: "world", type: "raster", source: "world" },
        { id: "photos", type: "raster", source: "photos", paint: { "raster-opacity": ["interpolate", ["linear"], ["zoom"], 7.5, 0, 8.5, 1] } },
        { id: "basin-fill", type: "fill", source: "basin", paint: { "fill-color": "#ffe066", "fill-opacity": 0.08 } },
        { id: "rivers", type: "line", source: "rivers", minzoom: 8, paint: { "line-color": "#4fc3f7", "line-width": 2 } },
        { id: "basin-line", type: "line", source: "basin", paint: { "line-color": "#ffe066", "line-width": 3 } },
        { id: "stations", type: "circle", source: "stations", minzoom: 8, paint: { "circle-radius": 7, "circle-color": ["get", "color"], "circle-stroke-color": "#ffffff", "circle-stroke-width": 2 } }
      ]
    };
  }
  function drawEarth(box) {
    var E = cfg.earth, map = null, left = false;
    box.innerHTML = '<div class="t-toolbar earth-bar">' + E.views.map(function (v, i) { return '<button class="btn" type="button" data-i="' + i + '">' + esc(v.label) + "</button>"; }).join("") + "</div>" +
      '<div class="earth-stage"><div class="earth-map" role="region" aria-label="3D Earth showing Tainan and the Yanshui basin"></div><p class="t-fallback">Loading the 3D Earth…</p></div>' +
      '<p class="small" style="margin-top:8px">' + esc(E.note) + "</p>";
    var buttons = box.querySelectorAll("button"), message = $(".t-fallback", box);
    Array.prototype.forEach.call(buttons, function (b) { b.disabled = true; });
    cleanup = function () {
      left = true;
      if (map) { var c = map.getCenter(); earthView = { center: [c.lng, c.lat], zoom: map.getZoom(), pitch: map.getPitch(), bearing: map.getBearing() }; map.remove(); }
    };
    loadEarthLibrary().then(function () {
      if (left) return;                                    /* the reader already went to another page */
      var start = E.views[0].camera, first = !earthView;
      var camera = earthView || Object.assign({}, start, { center: [start.center[0] - 100, start.center[1]] });
      map = new maplibregl.Map(Object.assign({ container: $(".earth-map", box), style: earthStyle(), maxPitch: 75, cooperativeGestures: true, attributionControl: { compact: false } }, camera));
      map.addControl(new maplibregl.NavigationControl({ visualizePitch: true }), "top-right");
      message.style.display = "none";
      /* Turn the Earth until Taiwan faces us, unless the reader has already taken over. */
      var touched = false;
      map.once("style.load", function () { if (first && !touched) map.easeTo(Object.assign({ duration: 5000 }, start)); });
      new maplibregl.Marker({ element: el("div", { class: "earth-tag" }, esc(E.marker.label)), anchor: "bottom" }).setLngLat(E.marker.at).addTo(map);
      Array.prototype.forEach.call(buttons, function (b) {
        b.disabled = false;
        b.addEventListener("click", function () { touched = true; map.flyTo(Object.assign({ duration: 4000 }, E.views[+b.getAttribute("data-i")].camera)); });
      });
      map.on("click", "stations", function (e) {
        var s = stationById(e.features[0].properties.id), w = stationWorst(s);
        new maplibregl.Popup({ maxWidth: "260px" }).setLngLat([+s.lon, +s.lat])
          .setHTML("<strong>" + esc(s.station_id + " " + s.station_name) + "</strong><br>" + esc(s.reach + " · " + s.district) + "<br>" + esc(w.text) + (w.when ? "<br>" + esc("Latest: " + w.when) : "")).addTo(map);
      });
      map.on("mouseenter", "stations", function () { map.getCanvas().style.cursor = "pointer"; });
      map.on("mouseleave", "stations", function () { map.getCanvas().style.cursor = ""; });
    }).catch(function (err) {
      if (left) return;
      if (map) { map.remove(); map = null; }
      message.style.display = "";
      message.textContent = err.message === "no internet" ? "The 3D Earth needs an internet connection. The rest of the dashboard works without it. Connect and reload the page to try again." : "This browser could not draw the 3D Earth. The rest of the dashboard still works.";
    });
  }

  /* ----- 3D terrain ----- */
  var terrainLayers = { colors: true, contours: true, river: true, stations: true, subbasins: false, townships: false, water: false, built: false };   /* kept while the reader moves between pages */
  function pageTerrain(view) {
    var T = cfg.terrain, LC = T.layerColors, ready = !!overlays.subbasins, builtYears = Object.keys(overlays.built_up || {});
    function layerButton(id, key, text) { return '<button class="btn" id="' + id + '" aria-pressed="' + terrainLayers[key] + '"' + (ready ? "" : " disabled") + ">" + text + "</button>"; }
    var params = Object.keys(cfg.parameters);
    var h = noticeHTML() +
      '<div class="t-layout"><div class="card"><div class="t-toolbar">' +
      '<button class="btn" id="tbColors" aria-pressed="' + terrainLayers.colors + '">Elevation colours</button>' +
      '<button class="btn" id="tbContours" aria-pressed="' + terrainLayers.contours + '">Contours</button>' +
      '<button class="btn" id="tbRiver" aria-pressed="' + terrainLayers.river + '">River</button>' +
      '<button class="btn" id="tbStations" aria-pressed="' + terrainLayers.stations + '">Stations</button>' +
      layerButton("tbSub", "subbasins", "Sub-basins") + layerButton("tbTown", "townships", "Townships") +
      layerButton("tbWater", "water", "Water-level stations") + layerButton("tbBuilt", "built", "Built-up land") +
      '<label class="range">Built-up year <select id="tbYear" class="t-select">' + builtYears.map(function (y, k) { return "<option" + (k === builtYears.length - 1 ? " selected" : "") + ">" + y + "</option>"; }).join("") + "</select></label>" +
      '<label class="range">Exaggeration <input type="range" id="tbEx" min="1" max="' + T.maxExaggeration + '" step="1" value="' + T.defaultExaggeration + '"><span id="tbExV"></span>×</label>' +
      '<label class="range">Tilt <input type="range" id="tbTilt" min="0" max="80" step="1" value="' + T.defaultTilt + '"><span id="tbTiltV"></span>°</label>' +
      '<button class="btn" id="tbRot">Rotate 45°</button><button class="btn" id="tbReset">Reset view</button></div>' +
      '<div class="t-wrap"><div class="t-stage" id="stage"><div class="t-canvas" id="glHost"></div><div class="t-labels" id="labels2"></div><div class="t-labels" id="labels"></div>' +
      '<div class="t-readout"><span id="readout">Move the pointer over the terrain</span><span>Drag to rotate · scroll to zoom · right-drag to pan</span></div></div><div class="t-legend" id="legend"></div></div>' +
      '<p class="small t-note" style="margin-top:8px">' + esc(T.terrainNote) + " Contours every " + T.minorContour + " m, heavier every " + T.majorContour + " m." + (ready ? "" : " The extra layers are not ready. Stop the dashboard program and start it again; if that does not help, run analyst_agent.overlays.") + '</p><div id="waterList"></div></div>' +
      '<div class="card t-side"><div class="card-head"><h2>Stations</h2></div><div class="field" style="margin-bottom:10px"><label for="pinBy">Colour pins by</label><select id="pinBy"><option value="reach">Reach</option><option value="station">Each station</option>' +
      params.filter(function (p) { return cfg.parameters[p].rule && stationsWith(p).length; }).map(function (p) { return '<option value="' + p + '">Latest ' + esc(cfg.parameters[p].label) + " against target</option>"; }).join("") + '</select></div><div class="dir" id="dir"></div></div></div>';
    view.innerHTML = h;

    var ex = T.defaultExaggeration;
    $("#tbExV").textContent = ex; $("#tbTiltV").textContent = T.defaultTilt;
    var rampCss = T.ramp.map(function (s) { return s[1] + " " + Math.min(100, s[0]) + "%"; }).join(",");

    var G = terrainGrid, ncols = G.ncols, nrows = G.nrows;
    var kmLng = 111.32 * Math.cos(23.04 * Math.PI / 180), kmLat = 110.6;
    var W = (ncols - 1) * G.dlng * kmLng, Hh = (nrows - 1) * G.dlat * kmLat;
    function toXZ(lng, lat) { return [(lng - G.lng0) * kmLng - W / 2, (G.lat0 - lat) * kmLat - Hh / 2]; }
    function elevAt(lng, lat) {
      var c = (lng - G.lng0) / G.dlng, r = (G.lat0 - lat) / G.dlat;
      if (c < 0 || r < 0 || c > ncols - 1 || r > nrows - 1) return 0;
      var c0 = Math.min(ncols - 2, Math.floor(c)), r0 = Math.min(nrows - 2, Math.floor(r)), fc = c - c0, fr = r - r0;
      var z = G.z, a = z[r0 * ncols + c0], b = z[r0 * ncols + c0 + 1], d = z[(r0 + 1) * ncols + c0], e = z[(r0 + 1) * ncols + c0 + 1];
      return (a * (1 - fc) + b * fc) * (1 - fr) + (d * (1 - fc) + e * fc) * fr;
    }
    function hex(c) { return [parseInt(c.slice(1, 3), 16) / 255, parseInt(c.slice(3, 5), 16) / 255, parseInt(c.slice(5, 7), 16) / 255]; }
    var ramp = T.ramp.map(function (s) { return { z: s[0], c: hex(s[1]) }; });
    function rampColor(z) {
      if (z <= ramp[0].z) return ramp[0].c;
      for (var i = 1; i < ramp.length; i++) if (z <= ramp[i].z) {
        var t = (z - ramp[i - 1].z) / (ramp[i].z - ramp[i - 1].z), a = ramp[i - 1].c, b = ramp[i].c;
        return [a[0] + (b[0] - a[0]) * t, a[1] + (b[1] - a[1]) * t, a[2] + (b[2] - a[2]) * t];
      }
      return ramp[ramp.length - 1].c;
    }
    var SEA = hex(T.seaColor || "#cfe3ec");

    var state = Object.assign(terrainLayers, { pinBy: "reach", sel: null });
    var host = $("#glHost"), stage = $("#stage"), renderer;
    try {
      if (typeof THREE === "undefined") throw new Error("three.js did not load");
      renderer = new THREE.WebGLRenderer({ antialias: true });
    } catch (err) {
      host.innerHTML = '<div class="t-fallback"><div><strong>3D view is not available here.</strong><p style="margin-top:6px">This browser could not start WebGL (' + esc(err.message) + "). The other pages work normally.</p></div></div>";
      buildDirectory(null);
      cleanup = function () {};
      return;
    }
    renderer.setPixelRatio(Math.min(window.devicePixelRatio || 1, 2));
    host.appendChild(renderer.domElement);
    var scene = new THREE.Scene();
    scene.background = new THREE.Color(cssVar("--stage") || "#f3f3f0");
    var camera = new THREE.PerspectiveCamera(45, 1, 0.1, 600);
    scene.add(new THREE.AmbientLight(0xffffff, 0.55));
    var sun = new THREE.DirectionalLight(0xffffff, 0.95); sun.position.set(-30, 30, 18); scene.add(sun);

    /* terrain mesh */
    var nv = ncols * nrows, pos = new Float32Array(nv * 3), colHyp = new Float32Array(nv * 3), colPlain = new Float32Array(nv * 3), colors = new Float32Array(nv * 3);
    var i, r, c, zz, col, pl;
    for (r = 0; r < nrows; r++) for (c = 0; c < ncols; c++) {
      i = r * ncols + c; zz = G.z[i];
      pos[i * 3] = c * G.dlng * kmLng - W / 2; pos[i * 3 + 2] = r * G.dlat * kmLat - Hh / 2;
      col = zz < 0.4 ? SEA : rampColor(zz);
      colHyp.set(col, i * 3);
      pl = zz < 0.4 ? SEA : [0.78 + zz / 700, 0.8 + zz / 700, 0.78 + zz / 700];
      colPlain.set(pl, i * 3);
    }
    var idx = [];
    for (r = 0; r < nrows - 1; r++) for (c = 0; c < ncols - 1; c++) { i = r * ncols + c; idx.push(i, i + ncols, i + 1, i + 1, i + ncols, i + ncols + 1); }
    var geom = new THREE.BufferGeometry();
    geom.setAttribute("position", new THREE.BufferAttribute(pos, 3));
    geom.setAttribute("color", new THREE.BufferAttribute(colors, 3));
    geom.setIndex(idx);
    var mesh = new THREE.Mesh(geom, new THREE.MeshLambertMaterial({ vertexColors: true, side: THREE.DoubleSide }));
    scene.add(mesh);

    var minorLines, majorLines, riverLine3, outline3, pinGroup = new THREE.Group();
    scene.add(pinGroup);

    /* Built-up share around every point of the mesh, 0 to 100. 255 means no satellite value. */
    var share = null, BUILT = hex(LC.built);
    function readShare() {
      var text = atob(overlays.built_up[$("#tbYear").value]); share = new Uint8Array(text.length);
      for (var k = 0; k < text.length; k++) share[k] = text.charCodeAt(k);
    }
    function applyColors() {
      colors.set(state.colors && !state.built ? colHyp : colPlain);
      if (state.built) {
        readShare();
        for (var k = 0; k < nv; k++) if (share[k] !== 255 && G.z[k] >= 0.4) {
          var t = Math.min(1, share[k] / T.builtFullAt);
          for (var j = 0; j < 3; j++) colors[k * 3 + j] = colPlain[k * 3 + j] * (1 - t) + BUILT[j] * t;
        }
      }
      geom.attributes.color.needsUpdate = true;
      drawLegend();
    }
    function drawLegend() {
      function ramp3(title, css, marks) { return "<strong>" + title + '</strong><div class="t-ramp" style="background:linear-gradient(90deg,' + css + ')"></div><div class="t-ramp-labels">' + marks.map(function (m) { return "<span>" + m + "</span>"; }).join("") + "</div>"; }
      function key(shape, color, text) { return '<div class="t-key"><i class="' + shape + '" style="--c:' + color + '"></i>' + esc(text) + "</div>"; }
      var h = state.built ? ramp3("Built-up share in " + esc($("#tbYear").value) + " (%)", "#cdd2cd," + LC.built, ["0", T.builtFullAt / 2, T.builtFullAt + "+"])
        : state.colors ? ramp3("Elevation (m)", rampCss, ["0", "50", "100+"]) : "";
      h += key("line", "#17201d", "Basin outline");
      if (state.river) h += key("line", "#0b62a0", "Yanshui River") + key("line", "#5aaede", "Smaller streams");
      if (state.subbasins) h += key("line", LC.subbasin, "Sub-basins");
      if (state.townships) h += key("line", LC.township, "Township borders");
      if (state.stations) h += cfg.reaches.map(function (r) { return state.pinBy === "reach" ? key("dot", r.color, r.label) : ""; }).join("");
      if (state.water) h += key("gem", LC.waterActive, "Water level, active") + key("gem", LC.waterClosed, "Water level, closed");
      $("#legend").innerHTML = h;
    }
    function applyHeights() {
      for (var k = 0; k < nv; k++) pos[k * 3 + 1] = G.z[k] / 1000 * ex;
      geom.attributes.position.needsUpdate = true;
      geom.computeVertexNormals(); geom.computeBoundingSphere(); geom.computeBoundingBox();
    }
    function contourSegments(levels) {
      var out = [], z = G.z, lv, r2, c2, a, b, d, e, pts, tl, tr, br, bl;
      function edge(v1, v2, L, x1, y1, x2, y2) { var t = (L - v1) / (v2 - v1); return [x1 + (x2 - x1) * t, y1 + (y2 - y1) * t]; }
      for (var li = 0; li < levels.length; li++) {
        lv = levels[li];
        for (r2 = 0; r2 < nrows - 1; r2++) for (c2 = 0; c2 < ncols - 1; c2++) {
          tl = z[r2 * ncols + c2]; tr = z[r2 * ncols + c2 + 1]; bl = z[(r2 + 1) * ncols + c2]; br = z[(r2 + 1) * ncols + c2 + 1];
          pts = [];
          if ((tl < lv) !== (tr < lv)) pts.push(edge(tl, tr, lv, c2, r2, c2 + 1, r2));
          if ((tr < lv) !== (br < lv)) pts.push(edge(tr, br, lv, c2 + 1, r2, c2 + 1, r2 + 1));
          if ((bl < lv) !== (br < lv)) pts.push(edge(bl, br, lv, c2, r2 + 1, c2 + 1, r2 + 1));
          if ((tl < lv) !== (bl < lv)) pts.push(edge(tl, bl, lv, c2, r2, c2, r2 + 1));
          for (var p = 0; p + 1 < pts.length; p += 2) out.push([pts[p], pts[p + 1], lv]);
        }
      }
      return out;
    }
    var maxZ = 0; for (i = 0; i < nv; i++) if (G.z[i] > maxZ) maxZ = G.z[i];
    var minorLv = [], majorLv = [];
    for (var L = T.minorContour; L < maxZ; L += T.minorContour) (L % T.majorContour === 0 ? majorLv : minorLv).push(L);
    var minorSeg = contourSegments(minorLv), majorSeg = contourSegments(majorLv);
    function segGeometry(segs) {
      var arr = new Float32Array(segs.length * 6);
      segs.forEach(function (s, k) {
        for (var e2 = 0; e2 < 2; e2++) {
          arr[k * 6 + e2 * 3] = s[e2][0] * G.dlng * kmLng - W / 2;
          arr[k * 6 + e2 * 3 + 1] = s[2] / 1000 * ex + 0.012;
          arr[k * 6 + e2 * 3 + 2] = s[e2][1] * G.dlat * kmLat - Hh / 2;
        }
      });
      var g = new THREE.BufferGeometry(); g.setAttribute("position", new THREE.BufferAttribute(arr, 3)); return g;
    }
    function buildContours() {
      [minorLines, majorLines].forEach(function (o) { if (o) { scene.remove(o); o.geometry.dispose(); } });
      minorLines = new THREE.LineSegments(segGeometry(minorSeg), new THREE.LineBasicMaterial({ color: 0x3a4a40, transparent: true, opacity: 0.22 }));
      majorLines = new THREE.LineSegments(segGeometry(majorSeg), new THREE.LineBasicMaterial({ color: 0x2a362e, transparent: true, opacity: 0.6 }));
      minorLines.visible = majorLines.visible = state.contours;
      scene.add(minorLines); scene.add(majorLines);
    }
    function buildRiver() {
      if (riverLine3) { scene.remove(riverLine3); riverLine3.children.forEach(function (o) { o.geometry.dispose(); }); }
      var vs = [], main = [];
      function addLine(list, coords, up) {
        for (var k = 0; k + 1 < coords.length; k++) [coords[k], coords[k + 1]].forEach(function (q) {
          var xz = toXZ(q[0], q[1]); list.push(new THREE.Vector3(xz[0], elevAt(q[0], q[1]) / 1000 * ex + up, xz[1]));
        });
      }
      riverLine.features.forEach(function (f) {
        var g = f.geometry, list = f.properties.kind === "main" ? main : vs;
        if (g.type === "LineString") addLine(list, g.coordinates, 0.05); else g.coordinates.forEach(function (ring) { addLine(list, ring, 0.07); });
      });
      riverLine3 = new THREE.Group();
      riverLine3.add(new THREE.LineSegments(new THREE.BufferGeometry().setFromPoints(vs), new THREE.LineBasicMaterial({ color: 0x5aaede })));
      riverLine3.add(new THREE.LineSegments(new THREE.BufferGeometry().setFromPoints(main), new THREE.LineBasicMaterial({ color: 0x0b62a0 })));
      riverLine3.visible = state.river; scene.add(riverLine3);
      var edge = [];
      basinLine.features[0].geometry.coordinates.forEach(function (ring) { addLine(edge, ring, 0.06); });
      if (outline3) { scene.remove(outline3); outline3.geometry.dispose(); }
      outline3 = new THREE.LineSegments(new THREE.BufferGeometry().setFromPoints(edge), new THREE.LineBasicMaterial({ color: 0x17201d }));
      scene.add(outline3);
    }
    /* Extra layers. Each is a group that is rebuilt when the heights are stretched. */
    var extra = new THREE.Group(), tags = []; scene.add(extra);
    function buildExtra() {
      while (extra.children.length) { var o = extra.children.pop(); o.geometry.dispose(); }
      tags.forEach(function (t) { t.el.remove(); }); tags = [];
      function border(lines, color, up, wide) {
        var pts = [];
        lines.forEach(function (line) {
          for (var k = 0; k + 1 < line.length; k++) {
            var a = line[k], b = line[k + 1];
            /* Townships reach beyond the map, so leave out what lies outside it. */
            if (!onMap(a) || !onMap(b)) continue;
            for (var w = 0; w < wide; w++) [a, b].forEach(function (q) {
              var xz = toXZ(q[0], q[1]); pts.push(new THREE.Vector3(xz[0] + w * 0.035, elevAt(q[0], q[1]) / 1000 * ex + up, xz[1] + w * 0.035));
            });
          }
        });
        extra.add(new THREE.LineSegments(new THREE.BufferGeometry().setFromPoints(pts), new THREE.LineBasicMaterial({ color: new THREE.Color(color) })));
      }
      function tag(at, up, cls, html) {
        var xz = toXZ(at[0], at[1]), l = el("div", { class: cls }, html);
        $("#labels2").appendChild(l);
        tags.push({ el: l, at: new THREE.Vector3(xz[0], elevAt(at[0], at[1]) / 1000 * ex + up, xz[1]) });
      }
      if (state.townships) overlays.townships.forEach(function (q) {
        border(q.lines, LC.township, 0.09, 1);
        tag(q.label_at, 0.1, "t-name", esc(q.name_en) + "<br>" + esc(q.name));
      });
      if (state.subbasins) overlays.subbasins.forEach(function (q) {
        border([q.outline], LC.subbasin, 0.12, 3);
        tag(q.label_at, 0.1, "t-name sub", esc(q.name_en + " " + q.name) + "<br>" + fmt(q.area_km2, 1) + " km²");
      });
      if (state.water) overlays.water_stations.forEach(function (q) {
        var xz = toXZ(q.lon, q.lat), y = elevAt(q.lon, q.lat) / 1000 * ex;
        var gem = new THREE.Mesh(new THREE.OctahedronGeometry(q.active ? 0.42 : 0.3), new THREE.MeshBasicMaterial({ color: new THREE.Color(q.active ? LC.waterActive : LC.waterClosed) }));
        gem.position.set(xz[0], y + 0.45, xz[1]); extra.add(gem);
        if (q.active) tag([q.lon, q.lat], 1, "t-name water", esc(q.name));
      });
    }
    function onMap(q) { return q[0] >= G.lng0 && q[0] <= G.lng0 + (ncols - 1) * G.dlng && q[1] <= G.lat0 && q[1] >= G.lat0 - (nrows - 1) * G.dlat; }
    function listWater() {
      var box = $("#waterList"); box.innerHTML = "";
      if (!state.water) return;
      box.innerHTML = '<h3 style="margin:14px 0 6px">Water-level stations in the basin</h3><div id="waterTable"></div><p class="small" style="margin-top:8px">' +
        esc("This is the official station list. Daily readings are loaded for 新市 only, and they are paused until the sudden drop in 2006 is explained. " +
          (overlays.water_stations_left_out.length ? "Left out: " + overlays.water_stations_left_out.map(function (q) { return q.name + " (" + q.id + ", " + q.river + ")"; }).join(" and ") + ". The list places them here, but their river and address belong elsewhere." : "")) + "</p>";
      makeTable($("#waterTable"), [{ key: "id", label: "ID" }, { key: "name", label: "Name" }, { key: "river", label: "River" },
        { key: "state", label: "Status", html: function (q) { return pill(q.active ? "good" : "none", q.state); } },
        { key: "since", label: "Since" }, { key: "a1", label: "Alert level 1 (m)", num: true }, { key: "a2", label: "Alert level 2 (m)", num: true }],
        overlays.water_stations.map(function (q) { return { id: q.id, name: q.name, river: q.river, active: q.active, state: q.active ? "Active" : "Closed", since: q.since || "not listed", a1: q.alert_1 == null ? "not set" : q.alert_1, a2: q.alert_2 == null ? "not set" : q.alert_2 }; }));
    }
    var labelEls = {}, pinMeshes = {};
    function pinColor(s) {
      if (state.pinBy === "station") return stationColor(s.station_id);
      if (state.pinBy === "reach") return reachColor(s.reach);
      var lv = latestValue(s.station_id, state.pinBy), st = lv ? statusOf(state.pinBy, +lv.value) : "none";
      return st === "good" ? cssVar("--good") : st === "caution" ? cssVar("--caution") : st === "alert" ? cssVar("--alert") : "#8899a6";
    }
    function buildPins() {
      while (pinGroup.children.length) { var o = pinGroup.children.pop(); o.geometry && o.geometry.dispose(); }
      var lab = $("#labels"); lab.innerHTML = ""; labelEls = {}; pinMeshes = {};
      stations.forEach(function (s) {
        var lng = +s.lon, lat = +s.lat, xz = toXZ(lng, lat), y = elevAt(lng, lat) / 1000 * ex + 0.05, colr = pinColor(s);
        var ball = new THREE.Mesh(new THREE.SphereGeometry(0.36, 20, 14), new THREE.MeshBasicMaterial({ color: new THREE.Color(colr) }));
        ball.position.set(xz[0], y + 1.3, xz[1]);
        var pole = new THREE.Line(new THREE.BufferGeometry().setFromPoints([new THREE.Vector3(xz[0], y, xz[1]), new THREE.Vector3(xz[0], y + 1.3, xz[1])]), new THREE.LineBasicMaterial({ color: 0x17201d }));
        pinGroup.add(ball); pinGroup.add(pole);
        pinMeshes[s.station_id] = ball;
        var l = el("div", { class: "t-pin" + (state.sel === s.station_id ? " sel" : "") }, esc(s.station_id));
        l.style.background = colr; labelEls[s.station_id] = l;
        lab.appendChild(l);
      });
      pinGroup.visible = state.stations; lab.style.display = state.stations ? "" : "none";
    }
    function rebuildAll() { applyHeights(); buildContours(); buildRiver(); buildExtra(); buildPins(); dirty = true; }

    /* camera */
    var home = new THREE.Vector3(0, 0.3, 0);
    if (stations.length) { var cx = 0, cz = 0; stations.forEach(function (s) { var q = toXZ(+s.lon, +s.lat); cx += q[0]; cz += q[1]; }); home.set(cx / stations.length, 0.3, cz / stations.length); }
    var HOME_DIST = 30;
    var cam = { target: home.clone(), az: THREE.MathUtils.degToRad(T.defaultBearing), pol: THREE.MathUtils.degToRad(T.defaultTilt), dist: HOME_DIST };
    function placeCamera() {
      var sp = Math.sin(cam.pol), p = cam.target.clone().add(new THREE.Vector3(cam.dist * sp * Math.sin(cam.az), cam.dist * Math.cos(cam.pol), cam.dist * sp * Math.cos(cam.az)));
      camera.position.copy(p); camera.lookAt(cam.target);
    }
    var dirty = true, raf = 0, disposed = false;
    function size() {
      var w = stage.clientWidth, hh = stage.clientHeight;
      renderer.setSize(w, hh, false); renderer.domElement.style.width = "100%"; renderer.domElement.style.height = "100%";
      camera.aspect = w / Math.max(1, hh); camera.updateProjectionMatrix(); dirty = true;
    }
    var v3 = new THREE.Vector3();
    function frame() {
      if (disposed) return;
      raf = requestAnimationFrame(frame);
      if (!dirty) return;
      dirty = false; placeCamera(); renderer.render(scene, camera);
      var w = stage.clientWidth, hh = stage.clientHeight;
      function put(l, at) {
        v3.copy(at).project(camera);
        if (v3.z > 1 || v3.z < -1) { l.style.display = "none"; return; }
        l.style.display = ""; l.style.left = ((v3.x * 0.5 + 0.5) * w) + "px"; l.style.top = ((-v3.y * 0.5 + 0.5) * hh) + "px";
      }
      stations.forEach(function (s) { var m = pinMeshes[s.station_id], l = labelEls[s.station_id]; if (m && l) put(l, m.position); });
      tags.forEach(function (t) { put(t.el, t.at); });
    }

    /* pointer controls */
    var ptrs = {}, lastPinch = 0, canvas = renderer.domElement;
    function syncTilt() { var d = Math.round(THREE.MathUtils.radToDeg(cam.pol)); $("#tbTilt").value = d; $("#tbTiltV").textContent = d; }
    canvas.addEventListener("contextmenu", function (e) { e.preventDefault(); });
    canvas.addEventListener("pointerdown", function (e) { canvas.setPointerCapture(e.pointerId); ptrs[e.pointerId] = { x: e.clientX, y: e.clientY, b: e.button }; if (Object.keys(ptrs).length === 2) lastPinch = 0; });
    canvas.addEventListener("pointerup", function (e) { delete ptrs[e.pointerId]; });
    canvas.addEventListener("pointercancel", function (e) { delete ptrs[e.pointerId]; });
    canvas.addEventListener("pointermove", function (e) {
      var p = ptrs[e.pointerId];
      if (!p) { hover(e); return; }
      var keys = Object.keys(ptrs);
      if (keys.length === 2) {
        ptrs[e.pointerId] = { x: e.clientX, y: e.clientY, b: p.b };
        var a = ptrs[keys[0]], b = ptrs[keys[1]], d = Math.hypot(a.x - b.x, a.y - b.y);
        if (lastPinch) { cam.dist = Math.max(3, Math.min(90, cam.dist * lastPinch / d)); dirty = true; }
        lastPinch = d; return;
      }
      var dx = e.clientX - p.x, dy = e.clientY - p.y; p.x = e.clientX; p.y = e.clientY;
      if (p.b === 2 || e.shiftKey) {
        var s = cam.dist * 0.0017, rx = Math.cos(cam.az), rz = -Math.sin(cam.az), fx = -Math.sin(cam.az), fz = -Math.cos(cam.az);
        cam.target.x += -rx * dx * s + fx * dy * s; cam.target.z += -rz * dx * s + fz * dy * s;
      } else {
        cam.az -= dx * 0.006; cam.pol = Math.max(0.03, Math.min(1.45, cam.pol - dy * 0.005)); syncTilt();
      }
      dirty = true;
    });
    canvas.addEventListener("wheel", function (e) { e.preventDefault(); cam.dist = Math.max(3, Math.min(90, cam.dist * Math.exp(e.deltaY * 0.0012))); dirty = true; }, { passive: false });
    var ray = new THREE.Raycaster(), ndc = new THREE.Vector2(), hoverBusy = false;
    function hover(e) {
      if (hoverBusy) return; hoverBusy = true;
      requestAnimationFrame(function () {
        hoverBusy = false; if (disposed) return;
        var rect = canvas.getBoundingClientRect();
        ndc.set(((e.clientX - rect.left) / rect.width) * 2 - 1, -((e.clientY - rect.top) / rect.height) * 2 + 1);
        ray.setFromCamera(ndc, camera);
        var hit = ray.intersectObject(mesh)[0], ro = $("#readout");
        if (!ro) return;
        if (!hit) { ro.textContent = "Move the pointer over the terrain"; return; }
        var lng = G.lng0 + (hit.point.x + W / 2) / kmLng, lat = G.lat0 - (hit.point.z + Hh / 2) / kmLat;
        ro.textContent = lat.toFixed(4) + "° N, " + lng.toFixed(4) + "° E · " + fmt(elevAt(lng, lat), 0) + " m";
        if (state.built) { var sh = share[Math.round((G.lat0 - lat) / G.dlat) * ncols + Math.round((lng - G.lng0) / G.dlng)]; if (sh != null && sh !== 255) ro.textContent += " · " + sh + "% built-up"; }
      });
    }

    /* controls */
    function toggle(id, key, fn) {
      var b = $("#" + id);
      b.addEventListener("click", function () { state[key] = !state[key]; b.setAttribute("aria-pressed", state[key]); fn(); drawLegend(); dirty = true; });
    }
    /* The surface can carry one colouring at a time. */
    function surface(other, id) { return function () { if (state.colors && state.built) { state[other] = false; $("#" + id).setAttribute("aria-pressed", "false"); } applyColors(); }; }
    toggle("tbColors", "colors", surface("built", "tbBuilt"));
    toggle("tbContours", "contours", function () { minorLines.visible = majorLines.visible = state.contours; });
    toggle("tbRiver", "river", function () { if (riverLine3) riverLine3.visible = state.river; });
    toggle("tbStations", "stations", function () { pinGroup.visible = state.stations; $("#labels").style.display = state.stations ? "" : "none"; });
    toggle("tbSub", "subbasins", buildExtra);
    toggle("tbTown", "townships", buildExtra);
    toggle("tbWater", "water", function () { buildExtra(); listWater(); });
    toggle("tbBuilt", "built", surface("colors", "tbColors"));
    $("#tbYear").addEventListener("change", function () { if (!state.built) $("#tbBuilt").click(); else { applyColors(); dirty = true; } });
    $("#tbEx").addEventListener("input", function (e) { ex = +e.target.value; $("#tbExV").textContent = ex; rebuildAll(); });
    $("#tbTilt").addEventListener("input", function (e) { cam.pol = THREE.MathUtils.degToRad(+e.target.value); $("#tbTiltV").textContent = e.target.value; dirty = true; });
    $("#tbRot").addEventListener("click", function () { cam.az += Math.PI / 4; dirty = true; });
    $("#tbReset").addEventListener("click", function () {
      cam.target.copy(home); cam.az = THREE.MathUtils.degToRad(T.defaultBearing); cam.pol = THREE.MathUtils.degToRad(T.defaultTilt); cam.dist = HOME_DIST; syncTilt(); state.sel = null; refreshDir(); dirty = true;
    });
    $("#pinBy").addEventListener("change", function (e) { state.pinBy = e.target.value; buildPins(); refreshDir(); drawLegend(); dirty = true; });

    function select(id) {
      state.sel = id; var s = stationById(id);
      if (s) { var xz = toXZ(+s.lon, +s.lat); cam.target.set(xz[0], elevAt(+s.lon, +s.lat) / 1000 * ex, xz[1]); cam.dist = Math.min(cam.dist, 16); }
      Object.keys(labelEls).forEach(function (k) { labelEls[k].classList.toggle("sel", k === id); });
      refreshDir(); dirty = true;
    }
    function refreshDir() { buildDirectory(select); }
    function buildDirectory(onPick) {
      var d = $("#dir"); if (!d) return;
      d.innerHTML = "";
      var list = stations.slice().sort(function (a, b) { return (+b.elevation_m) - (+a.elevation_m); });
      list.forEach(function (s) {
        var own = params.filter(function (q) { return latestValue(s.station_id, q); })[0];
        var pb = (state.pinBy === "reach" || state.pinBy === "station") ? own : state.pinBy, lv = latestValue(s.station_id, pb), st = lv ? statusOf(pb, +lv.value) : "none";
        var b = el("button", { class: "dir-card" + (state.sel === s.station_id ? " sel" : ""), type: "button" },
          '<div class="row"><span class="name"><span class="dot" style="background:' + (state.pinBy === "reach" ? reachColor(s.reach) : stationColor(s.station_id)) + '"></span>' + esc(s.station_id + " " + s.station_name) + "</span></div>" +
          '<div class="row small"><span>' + esc(s.reach) + " · " + esc(s.district) + "</span></div>" +
          '<div class="row small"><span>' + fmt(+s.elevation_m, 0) + " m · " + fmt(+s.built_up_pct, 0) + "% built-up</span>" + (lv ? pill(st, cfg.parameters[pb].label.replace("Groundwater ", "") + " " + fmt(+lv.value, digits(pb))) : "") + "</div>");
        if (onPick) b.addEventListener("click", function () { onPick(s.station_id); });
        d.appendChild(b);
      });
    }
    var ro = typeof ResizeObserver !== "undefined" ? new ResizeObserver(size) : null;
    if (ro) ro.observe(stage); else window.addEventListener("resize", size);

    applyColors(); rebuildAll(); listWater(); buildDirectory(select); size(); syncTilt(); frame();
    if (pendingStation) { select(pendingStation); pendingStation = null; }
    cleanup = function () {
      disposed = true; cancelAnimationFrame(raf);
      if (ro) ro.disconnect(); else window.removeEventListener("resize", size);
      geom.dispose(); extra.children.concat([minorLines, majorLines, outline3]).concat(riverLine3 ? riverLine3.children : []).forEach(function (o) { if (o) o.geometry.dispose(); });
      renderer.dispose();
    };
  }

  /* ---------- light and dark theme ---------- */
  var systemDark = window.matchMedia ? window.matchMedia("(prefers-color-scheme: dark)") : null;
  function savedTheme() { try { return localStorage.getItem("yanshui-theme"); } catch (e) { return null; } }
  function isDark() {
    var t = document.documentElement.getAttribute("data-theme");
    return t ? t === "dark" : !!(systemDark && systemDark.matches);
  }
  function labelThemeButton() {
    var dark = isDark(), b = $("#themeBtn");
    b.innerHTML = '<svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" aria-hidden="true">' +
      (dark ? '<circle cx="12" cy="12" r="4"/><path d="M12 2v3M12 19v3M2 12h3M19 12h3M5 5l2 2M17 17l2 2M19 5l-2 2M7 17l-2 2"/>' : '<path d="M20 14.5A8 8 0 1 1 9.5 4a6.5 6.5 0 0 0 10.5 10.5z"/>') +
      "</svg>" + (dark ? "Light mode" : "Dark mode");
  }
  /* Charts take their colours when drawn, so draw the page again and put the
     reader's choices back as they were. */
  function redrawInTheme() {
    labelThemeButton();
    var kept = {}, y = window.scrollY;
    Array.prototype.forEach.call(document.querySelectorAll("#view select[id], #view input[id]"), function (f) { kept[f.id] = f.value; });
    route();
    Object.keys(kept).forEach(function (id) {
      var f = document.getElementById(id);
      if (!f || f.value === kept[id]) return;
      f.value = kept[id];
      f.dispatchEvent(new Event(f.tagName === "SELECT" ? "change" : "input"));
    });
    window.scrollTo(0, y);
  }
  function startTheme() {
    labelThemeButton();
    $("#themeBtn").addEventListener("click", function () {
      var next = isDark() ? "light" : "dark";
      document.documentElement.setAttribute("data-theme", next);
      try { localStorage.setItem("yanshui-theme", next); } catch (e) { /* the choice then lasts until the page closes */ }
      redrawInTheme();
    });
    /* Follow the computer's setting until the reader chooses. */
    if (systemDark) systemDark.addEventListener("change", function () { if (!savedTheme()) redrawInTheme(); });
  }

  /* ---------- router ---------- */
  var RENDER = { overview: pageOverview, terrain: pageTerrain, quality: pageQuality, hydro: pageHydro, land: pageLand, floods: pageFloods, status: pageStatus };
  function route() {
    var id = (location.hash || "#/overview").replace("#/", "") || "overview";
    var page = cfg.pages.filter(function (p) { return p.id === id && p.enabled; })[0] || cfg.pages[0];
    if (cleanup) { cleanup(); cleanup = null; }
    killCharts();
    currentPage = page.id;
    setActive(page.id);
    $("#pageTitle").textContent = page.label;
    $("#pageSub").textContent = page.blurb || "";
    document.title = page.label + " · " + cfg.app.title;
    var view = $("#view"); view.innerHTML = "";
    try { RENDER[page.id](view); }
    catch (err) { view.innerHTML = '<div class="notice"><strong>This page could not be drawn.</strong><span>' + esc(err.message) + "</span></div>"; if (window.console) console.error(err); }
    window.scrollTo(0, 0);
  }

  /* ---------- start ---------- */
  getText("config.json").then(function (t) { cfg = JSON.parse(t); return Promise.all([getText(cfg.files.stations), getText(cfg.files.observations), getText(cfg.terrain.grid), getText(cfg.terrain.river), getText(cfg.terrain.basin), getText(cfg.files.basin), getText(cfg.terrain.overlays).catch(function () { return "{}"; })]); })
    .then(function (r) {
      stations = parseCSV(r[0]); obs = parseCSV(r[1]); terrainGrid = JSON.parse(r[2]); riverLine = JSON.parse(r[3]); basinLine = JSON.parse(r[4]); basin = JSON.parse(r[5]); overlays = JSON.parse(r[6]);
      buildNav(); route();
      window.addEventListener("hashchange", route);
      startTheme();
    })
    .catch(function (err) {
      $("#view").innerHTML = '<div class="notice"><strong>The data files could not be loaded.</strong><span>' + esc(err.message) + ". Is the local program running?</span></div>";
    });
})();

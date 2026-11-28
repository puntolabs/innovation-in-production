// Story version: scrolling story, then the dashboard (inserted by src/html_story.py before the dashboard markup).
// Everything lives inside this function so no name clashes with the dashboard script, which runs later.
// The dashboard's globals (S, D, render) are used only after it has started (window.STORY_DASH).
(function () {
  "use strict";
  const C = { navy: "#0E2742", terra: "#92362A", ink: "#1A1F26", grey: "#52514E", greySoft: "#8A8F98",
              line: "#D8DCE3", border: "#C3C9D2", card: "#F7F8FA", blue: "#2A6FBF", mid: "#4579BC", light: "#95BAE4" };
  const FONT = { family: "Nunito, sans-serif", size: 12, color: C.ink };
  const CFG = { displayModeBar: false, responsive: true };
  const HOVER = { font: { family: "Nunito, sans-serif" }, bgcolor: "#fff", bordercolor: C.border };
  const TYPE_COLOR = ["#2A6FBF", "#A8432F", "#0097A7", "#A8770B"];
  const TYPE_LABEL = ["Integrated: invents and makes", "Invents more than it makes", "Makes more than it invents", "Neither"];
  const TAB_TECH = { map: "mapTech", rank: "rankTech", gain: "gainTech", profile: "profTech", made: "madeTech" };
  const TAB_LEVEL = { gain: "gainLevel", made: "madeLevel" };
  const MONTHS = ["January", "February", "March", "April", "May", "June", "July", "August", "September", "October", "November", "December"];
  const reduced = () => window.matchMedia("(prefers-reduced-motion: reduce)").matches;
  const narrow = () => window.matchMedia("(max-width: 800px)").matches;
  const el = id => document.getElementById(id);

  let SD = null, current = null, dashReady = false, pending = null, readyResolve;
  window.STORY_READY = new Promise(res => { readyResolve = res; });

  // ---------- formatting ----------
  const pct = (x, d) => (100 * x).toFixed(d === undefined ? 0 : d) + "%";
  const num = x => Math.round(x).toLocaleString("en-US");
  const bn = x => "$" + Math.round(x).toLocaleString("en-US") + " billion";
  const B = s => `<span class="st-num">${s}</span>`;
  const shortMetro = n => { const [p, st] = n.split(", "); return p.split("-")[0] + (st ? ", " + st.split("-")[0] : ""); };
  const placeOnly = n => n.split(", ")[0].split("-")[0];
  const monthName = ym => { const [y, m] = ym.split("-"); return `${MONTHS[+m - 1]} ${y}`; };
  const listAnd = a => a.length < 2 ? a.join("") : a.slice(0, -1).join(", ") + " and " + a[a.length - 1];
  function approx(x) {   // words for a share, from the data
    const words = [[0.25, "about a quarter"], [1 / 3, "about a third"], [0.5, "about half"], [2 / 3, "about two thirds"], [0.75, "about three quarters"]];
    const w = words.find(([v]) => Math.abs(x - v) < 0.04);
    return w ? w[1] : pct(x);
  }
  function multipleWords(r) {
    if (r >= 1.8 && r < 2.25) return "doubled";
    if (r >= 2.75 && r < 3.3) return "tripled";
    return `grew ${r.toFixed(1)}-fold`;
  }
  function tierPcts(t) {   // whole percentages that add to 100 (largest remainder)
    const raw = t.map(x => x * 100), fl = raw.map(Math.floor);
    let left = 100 - fl.reduce((a, b) => a + b, 0);
    raw.map((x, i) => [x - fl[i], i]).sort((a, b) => b[0] - a[0]).forEach(([, i]) => { if (left > 0) { fl[i]++; left--; } });
    return fl;
  }
  const firmName = n => ({ "International Business Machines Corporation": "IBM", "GlobalFoundries Inc.": "GlobalFoundries",
                            "SEMICONDUCTOR COMPONENTS INDUSTRIES, LLC": "onsemi" })[n] ||
    n.replace(/,? (Inc\.?|Incorporated|Corporation|LLC|Limited)$/i, "");
  const accessed = s => (s.match(/accessed (\d{4}-\d{2}-\d{2})/) || [])[1] || "";

  async function unpack(id) {
    const b64 = el(id).textContent.trim();
    const bin = Uint8Array.from(atob(b64), c => c.charCodeAt(0));
    const stream = new Blob([bin]).stream().pipeThrough(new DecompressionStream("gzip"));
    return JSON.parse(await new Response(stream).text());
  }

  // ---------- derived numbers (all text comes from here) ----------
  function numbers() {
    const cap = SD.investment.capex, con = SD.investment.construction, ai = SD.ai;
    const totals = cap.years.map((y, i) => cap.companies.reduce((a, c) => a + (cap.values[c][i] || 0), 0));
    const last = cap.years.length - 1, first = 0;
    const dcLast = con.data_center.length - 1, dcMax = con.data_center.indexOf(Math.max(...con.data_center));
    const chMax = con.chips.indexOf(Math.max(...con.chips)), chLast = con.chips.length - 1;
    const tot = ai.years.map((y, i) => ai.hardware[i] + ai.software[i]);
    const win = (arr, [a, b]) => ai.years.reduce((s, y, i) => s + (y >= a && y <= b ? arr[i] : 0), 0);
    const wb = ai.windows.before, wa = ai.windows.after;
    const hwShare = y => { const i = ai.years.indexOf(y); return ai.hardware[i] / tot[i]; };
    const rows = SD.concentration.rows, row = (k, c) => rows.find(r => r.kind === k && r.code === c);
    return {
      capex: { totals, years: cap.years, last: totals[last], lastYear: cap.years[last], first: totals[first], firstYear: cap.years[first],
               mult: totals[last] / totals[first], complete: cap.n_companies[last] === cap.companies.length },
      con: { dcLast: con.data_center[dcLast], dcLastDate: con.dates[dcLast], dcLastFlag: con.flags[dcLast], dcIsRecord: dcLast === dcMax,
             dcMax: con.data_center[dcMax], dcMaxDate: con.dates[dcMax], dcFirst: con.data_center[0], dcFirstDate: con.dates[0],
             chMax: con.chips[chMax], chMaxDate: con.dates[chMax], chLast: con.chips[chLast], chLastDate: con.dates[chLast],
             chFall: 1 - con.chips[chLast] / con.chips[chMax] },
      ai: { before: win(tot, wb), after: win(tot, wa), wb, wa, hw0: hwShare(wb[0]), hw1: hwShare(wa[1]), y0: wb[0], y1: wa[1],
            swAfter: 1 - win(ai.hardware, wa) / win(tot, wa), advBefore: win(ai.adv, wb), advAfter: win(ai.adv, wa) },
      all: row("comparison", "all"), mf: row("comparison", "manufacturing_yes"), sw: row("comparison", "software_it"),
      cet: rows.filter(r => r.kind === "cet" || (r.kind === "subcategory" && r.code === "1.1")), row,
    };
  }

  // ---------- step texts ----------
  function fillTexts(N) {
    const cap = SD.investment.capex, con = N.con, a = N.ai;
    el("st-t-h1").innerHTML = `${listAnd(cap.companies)} spent ${B(bn(N.capex.last))} on property and equipment in ${N.capex.lastYear}, ` +
      `${B(N.capex.mult.toFixed(1) + " times")} what they spent in ${N.capex.firstYear} (${bn(N.capex.first)}).`;
    el("st-t-h2").innerHTML = `Data center construction is running at ${con.dcIsRecord ? "a record " : ""}${B(bn(con.dcLast) + " a year")} ` +
      `(${monthName(con.dcLastDate)}${con.dcLastFlag === "p" ? ", preliminary" : ""}), up from ${bn(con.dcFirst)} in ${monthName(con.dcFirstDate)}` +
      `${con.dcIsRecord ? "" : `; its record is ${bn(con.dcMax)} (${monthName(con.dcMaxDate)})`}. ` +
      `Chip and electronics plant construction peaked at ${B(bn(con.chMax))} in ${monthName(con.chMaxDate)} and has fallen ${B(pct(con.chFall))} since. ` +
      `The physical build-out is shifting from fabs to data centers.`;
    const sc = SD.semis_check, semi = SD.buildout.find(r => r.code === "1.1");
    let h3b = `AI patents ${multipleWords(a.after / a.before)} over these years.`, h3c = "";
    if (semi && sc && sc.clear) {   // only when the check rules out a move abroad (src/html_story.py, _semis_check)
      const drop = sc.firms.map(f => [f[0], f[3] - f[4]]).sort((x, y) => y[1] - x[1]).slice(0, 2).map(f => firmName(f[0]));
      const W = SD.change.windows, allChg = sc.us_all.after / sc.us_all.before - 1, fw = sc.fixed_weight_share;
      const overall = Math.abs(allChg) < sc.steady_band ? "held steady" : `${allChg > 0 ? "rose" : "fell"} ${pct(Math.abs(allChg))}`;
      const both = Math.round(100 * fw[0]) === Math.round(100 * fw[1]) ? `${pct(fw[0])} of their chip patents had US inventors in both periods`
        : `the share of their chip patents with US inventors went from ${pct(fw[0])} to ${pct(fw[1])}`;
      const exc = sc.exceptions.map(firmName);
      h3b += ` Semiconductor patents by US-based inventors fell ${pct(1 - semi.after / semi.before)} between ${W.before} and ${W.after}, ` +
        `while US patents overall ${overall}. ${approx(sc.explained).replace(/^about/, "About")} of the drop comes from the largest chip patenters, ` +
        `led by ${listAnd(drop)}, filing fewer chip patents.`;
      h3c = `Overall it doesn't look like a move abroad: for the top ${sc.firms.length} firms, ${both}.` +
        (exc.length ? ` However, ${exc.length === 1 ? "one" : "a few"}, such as ${listAnd(exc)}, did shift some chip invention abroad.` : "");
    }
    el("st-t-h3b").innerHTML = h3b;
    el("st-t-h3c").innerHTML = h3c;
    el("st-t-h3c").hidden = !h3c;
    const rest = r => tierPcts(r.tiers)[2], top5 = r => tierPcts(r.tiers)[0];
    el("st-t-s1a").innerHTML = `Across all patents, the top 5 metros hold ${B(top5(N.all) + "%")}, the next 15 another ${tierPcts(N.all.tiers)[1]}%, ` +
      `and everywhere else ${rest(N.all)}%.`;
    el("st-t-s1b").innerHTML = `Half of manufacturing-related invention sits in ${B(N.mf.m50 + " metros")}. Only ${top5(N.mf)}% is in the top 5, ` +
      `and ${B(rest(N.mf) + "%")} comes from outside the 20 largest hubs.`;
    el("st-t-s1c").innerHTML = `Half of software patents sit in ${B(N.sw.m50 + " metros")}, and only ${B(rest(N.sw) + "%")} ` +
      `come from outside the 20 largest hubs, against ${rest(N.mf)}% for manufacturing.`;
    const four = ["ai", "quantum", "hmi_xr", "advanced_computing"].map(c => N.row("cet", c)).filter(Boolean);
    const lo = Math.min(...four.map(r => r.top5)), hi = Math.max(...four.map(r => r.top5)), ai = N.row("cet", "ai");
    el("st-t-s2").innerHTML = `The top 5 metros hold ${B(`${Math.floor(100 * lo)}–${Math.round(100 * hi)}%`)} of AI, quantum, AR/VR and advanced computing patents, ` +
      `against ${pct(N.mf.top5)} for manufacturing-related patents. In AI, they are ${listAnd(ai.top5_names.map(shortMetro))}.`;
    const W = SD.change.windows;
    SD.change.cells.forEach((c, i) => {
      const k = "s3" + "abcd"[i], up = c.pts >= 0;
      el("st-h-" + k).textContent = `${placeOnly(c.name)}: ${c.label}`;
      el("st-t-" + k).innerHTML = `${placeOnly(c.name)} ${up ? "gained" : "lost"} ${B(Math.abs(c.pts).toFixed(1) + " points")} of the US share of ${c.label} patents ` +
        `between ${W.before} and ${W.after}, from ${num(c.before)} to ${num(c.after)} patents.`;
      el("st-x-" + k).dataset.explore = `tab=gain&tech=${c.code}&techlevel=subcategory&level=cbsa`;
    });
    const co = coloc(), ov = SD.colocation.overlap;
    el("st-h-s4").textContent = `In batteries, ${approx(ov)} of the patenting happens in the same metros as production`;
    const parts = [`Overlap index ${ov.toFixed(2)} (0 = different places, 1 = the same places).`];
    if (co.integ) parts.push(`${B(shortMetro(co.integ.name))} both invents and makes (${pct(co.integ.sp, 1)} of US battery patents, ${pct(co.integ.sm, 1)} of plants).`);
    const plants = x => x > 0 ? `${pct(x, 1)} of plants` : "no published plants";
    if (co.inv) parts.push(`${shortMetro(co.inv.name)} invents far more than it makes (${pct(co.inv.sp, 1)} of patents, ${plants(co.inv.sm)});`);
    if (co.mak) parts.push(`${shortMetro(co.mak.name)} makes more than it invents (${pct(co.mak.sm, 1)} of plants, ${pct(co.mak.sp, 1)} of patents).`);
    el("st-t-s4").innerHTML = parts.join(" ");
  }

  function coloc() {
    const rows = SD.colocation.rows.map(r => ({ name: r[0], sp: r[1], sm: r[2], typ: r[3], small: r[4] === 1, patents: r[5], estab: r[6],
                                                 lqp: r[7], lqm: r[8] }));
    const show = rows.filter(d => !d.small), m = d => Math.max(d.sp, d.sm);
    return { show,
      integ: show.filter(d => d.typ === 0).sort((a, b) => m(b) - m(a))[0],
      inv: show.filter(d => d.typ === 1).sort((a, b) => (b.sp - b.sm) - (a.sp - a.sm))[0],
      mak: show.filter(d => d.typ === 2).sort((a, b) => (b.sm - b.sp) - (a.sm - a.sp))[0] };
  }

  // ---------- charts ----------
  const baseLayout = extra => {   // no gridlines in the story's charts
    const l = Object.assign({ font: FONT, paper_bgcolor: "#fff", plot_bgcolor: "#fff", hoverlabel: HOVER,
      height: Math.max(260, el("st-chart").clientHeight), margin: { l: 56, r: 20, t: 16, b: 46 } }, extra);
    if (!l.geo) { l.xaxis = Object.assign({}, l.xaxis, { showgrid: false }); l.yaxis = Object.assign({}, l.yaxis, { showgrid: false }); }
    return l;
  };
  const setHead = (title, caveat, source, wip) => {
    el("st-chart-title").textContent = title; el("st-caveat").innerHTML = caveat;
    el("st-source").innerHTML = source ? `<b>Source:</b> ${source}` : ""; el("st-wip").hidden = !wip;
    el("st-sizekey").hidden = true;   // only the step 4 scatter shows it
  };
  const PATENT_SOURCE = () => `USPTO PatentsView, granted utility patents; Punto Labs taxonomy; Census CBSA 2023. Data built ${SD.built}.`;

  function drawCapex(N) {
    const cap = SD.investment.capex, x = cap.years.map(String), last = x.length - 1;
    const traces = [{ type: "bar", x, y: N.capex.totals, marker: { color: x.map((_, i) => i === last ? C.terra : C.navy) },
      text: N.capex.totals.map(t => "$" + Math.round(t) + "B"), textposition: "outside", cliponaxis: false, textfont: { size: 12, color: C.ink },
      hovertext: x.map((y, i) => `<b>${y}: ${bn(N.capex.totals[i])}</b><br>` + cap.companies.map(c => `${c}: ${cap.values[c][i] == null ? "–" : "$" + cap.values[c][i].toFixed(1) + "B"}`).join("<br>")),
      hoverinfo: "text", showlegend: false }];
    const g = (cap.guidance || []).filter(r => r.n > 0);
    if (g.length) traces.push({ type: "bar", x: g.map(r => String(r.year)), y: g.map(r => r.total), showlegend: false,
      marker: { color: "#fff", line: { color: C.navy, width: 1.5 } }, text: g.map(r => `guidance $${Math.round(r.total)}B` + (r.n < cap.companies.length ? ` (${r.n} of ${cap.companies.length})` : "")),
      textposition: "outside", cliponaxis: false, hoverinfo: "text", hovertext: g.map(r => `${r.year} company guidance: ${bn(r.total)}`) });
    Plotly.react("st-chart", traces, baseLayout({ bargap: 0.35,
      xaxis: { type: "category", tickfont: { size: 12 } }, yaxis: { title: { text: "$ billion" }, gridcolor: C.line, rangemode: "tozero" } }), CFG);
    const msft = "Microsoft's fiscal year ends in June and Oracle's in May; their values are placed in the year the fiscal year ends";
    setHead(`Capital expenditure of ${cap.companies.length} big tech companies, $ billion a year`,
      `Purchases of property and equipment, annual 10-K values. ${msft}. Amazon: gross purchases of property and equipment.` +
      (g.length ? " Outlined bar: company guidance." : ""),
      `SEC EDGAR, company 10-K filings (XBRL), accessed ${accessed(cap.sources[0])}.`);
  }

  function drawConstruction(N) {
    const con = SD.investment.construction, x = con.dates.map(d => d + "-01"), n = x.length - 1, c = N.con;
    const line = (y, name, color) => ({ type: "scatter", mode: "lines", x, y, name, line: { color, width: 2.5 },
      hovertemplate: `${name}: $%{y:.1f}B a year<extra>%{x|%b %Y}</extra>` });
    const ip = con.chips.indexOf(c.chMax);
    Plotly.react("st-chart", [line(con.chips, "Chip and electronics plants", C.blue), line(con.data_center, "Data centers", C.terra),
      { type: "scatter", mode: "markers", x: [x[ip], x[n]], y: [c.chMax, con.data_center[n]], marker: { size: 8, color: [C.blue, C.terra], line: { color: "#fff", width: 2 } }, hoverinfo: "skip", showlegend: false }],
      baseLayout({ showlegend: false, margin: { l: 56, r: narrow() ? 20 : 110, t: 30, b: 40 },
        xaxis: { type: "date", gridcolor: "rgba(0,0,0,0)", tickformat: "%Y", range: [x[0], x[n]] }, yaxis: { title: { text: "$ billion a year" }, gridcolor: C.line, rangemode: "tozero" },
        annotations: [
          { x: x[ip], y: c.chMax, text: `peak ${MONTHS[+con.dates[ip].slice(5) - 1].slice(0, 3)} ${con.dates[ip].slice(0, 4)}: $${Math.round(c.chMax)}B`, showarrow: false, yshift: 14, font: { size: 11, color: C.blue } },
          { x: x[n], y: con.data_center[n], text: narrow() ? "Data centers" : `Data centers<br>$${Math.round(con.data_center[n])}B`, xanchor: "left", xshift: 8, showarrow: false, font: { size: 11, color: C.terra }, align: "left" },
          { x: x[n], y: con.chips[n], text: narrow() ? "Chip plants" : `Chip and<br>electronics plants<br>$${Math.round(con.chips[n])}B`, xanchor: "left", xshift: 8, showarrow: false, font: { size: 11, color: C.blue }, align: "left" }] }), CFG);
    setHead("Private construction spending, $ billion a year",
      `Monthly, seasonally adjusted annual rate; latest month ${con.flags[n] === "p" ? "preliminary" : "as published"}. Data centers are a subcategory of office construction; chip and electronics plants of manufacturing (computer, electronic and electrical).`,
      con.source.replace(/; accessed/, ", accessed") + ".");
  }

  function drawBuildout() {
    const rows = SD.buildout.slice().reverse(), W = SD.change.windows;   // first in config = top bar
    const chg = rows.map(r => r.after / r.before - 1);
    const sign = x => (x >= 0 ? "+" : "−") + Math.abs(Math.round(100 * x)) + "%";
    const lo = Math.min(0, ...chg), hi = Math.max(0, ...chg);
    Plotly.react("st-chart", [{ type: "bar", orientation: "h", y: rows.map(r => r.label), x: chg,
      marker: { color: chg.map(c => c >= 0 ? C.blue : C.terra) },
      hovertext: rows.map((r, i) => `<b>${r.label}</b><br>${W.before}: ${num(r.before)} patents<br>${W.after}: ${num(r.after)} patents<br>${sign(chg[i])}`),
      hoverinfo: "text", showlegend: false }],
      baseLayout({ bargap: 0.35, margin: { l: 10, r: narrow() ? 20 : 40, t: 20, b: 46 },
        yaxis: { automargin: true, ticks: "", ticksuffix: "  ", tickfont: { size: narrow() ? 11 : 13 } },
        // labels to the right of the zero line, so they never run into the row names
        annotations: rows.map((r, i) => ({ x: Math.max(chg[i], 0), y: r.label, xanchor: "left", xshift: 6, showarrow: false,
          text: `<b>${sign(chg[i])}</b>  ${num(r.before)} → ${num(r.after)}`, font: { size: 12, color: C.ink } })),
        xaxis: { tickformat: "+.0%", range: [lo - 0.15, hi + (narrow() ? 0.9 : 0.6)], zeroline: true, zerolinecolor: C.greySoft, zerolinewidth: 1,
                 title: { text: `Change in US-inventor patents, ${W.before} to ${W.after}` }, fixedrange: true } }), CFG);
    setHead("Patents in the technologies the build-out runs on",
      `Patents capture chips and equipment well, but not data-center know-how, which firms rarely patent (Cohen, Nelson & Walsh 2000). ` +
      `Invention after 2021 isn't visible yet: patents take 2–3 years to be granted. Labels: patents in each period (US inventors, each patent split among its inventors); main code; data center / AI chip hardware = advanced-computing tag (any code).`,
      PATENT_SOURCE());
  }

  function tierBars(rows, opts) {
    const names = ["Top 5 metros", "Next 15", "Everywhere else"], colors = [C.navy, C.mid, C.light], greys = ["#8A8F98", "#B8BEC7", "#DDE1E7"];
    const tcol = ["#fff", "#fff", C.ink], pcts = rows.map(r => tierPcts(r.tiers));
    const nameLines = a => { const s = a.map(shortMetro), o = []; for (let i = 0; i < s.length; i += 3) o.push(s.slice(i, i + 3).join(", ")); return o.join("<br>"); };
    const traces = [0, 1, 2].map(k => ({ type: "bar", orientation: "h", name: names[k], y: rows.map(r => r.label), x: rows.map(r => r.tiers[k]),
      marker: { color: rows.map(r => r.small ? greys[k] : colors[k]), line: { color: "#fff", width: 2 } },
      text: pcts.map(p => p[k] + "%"), textposition: "inside", insidetextanchor: k === 0 && opts.ref != null ? "start" : "middle",
      textfont: { size: 12, color: rows.map(r => r.small ? C.ink : tcol[k]) },
      hovertext: rows.map((r, i) => `<b>${r.label}</b> · ${names[k].toLowerCase()}: ${pcts[i][k]}% of ${num(r.patents)} patents<br>` +
        (k === 0 ? nameLines(r.top5_names) : k === 1 ? nameLines(r.next15_names) : `${Math.max(0, r.n_metros - 20)} other metro and micro areas`)),
      hoverinfo: "text" }));
    const ann = rows.filter(r => r.small).map(r => ({ x: 1.01, xref: "paper", y: r.label, xanchor: "left", text: "too few patents", showarrow: false, font: { size: 11, color: C.greySoft } }));
    const shapes = [];
    if (opts.ref != null) {
      shapes.push({ type: "line", x0: opts.ref, x1: opts.ref, yref: "paper", y0: 0, y1: 1.12, line: { color: C.terra, width: 2, dash: "dot" } });
      ann.push({ x: opts.ref, yref: "paper", y: 1, yanchor: "bottom", yshift: 24, xanchor: "left", xshift: 2, text: opts.refLabel, showarrow: false, font: { size: 11, color: C.terra } });
    }
    const h = el("st-chart").clientHeight, rowH = Math.min(60, (h - 110) / Math.max(rows.length, 3));
    Plotly.react("st-chart", traces, baseLayout({ barmode: "stack", bargap: 0.28, height: Math.max(260, Math.min(h, 110 + rowH * Math.max(rows.length, opts.slots || 0))),
      margin: { l: 10, r: ann.some(a => a.x === 1.01) ? (narrow() ? 70 : 100) : 16, t: opts.ref != null ? 58 : 34, b: 42 },
      uniformtext: { mode: "hide", minsize: 10 },
      yaxis: { autorange: "reversed", automargin: true, ticks: "", ticksuffix: "  ", tickfont: { size: narrow() ? 10 : 12 } },
      xaxis: { title: { text: "Share of patents in US metro areas" }, tickformat: ".0%", range: [0, 1], gridcolor: C.line, fixedrange: true },
      legend: { orientation: "h", x: 0, y: 1, yanchor: "bottom", traceorder: "normal" }, shapes, annotations: ann }), CFG);
  }

  function drawTiers(n, N) {
    const rows = [Object.assign({}, N.all, { label: "All patents" }), Object.assign({}, N.mf, { label: narrow() ? "Manufacturing" : "Manufacturing-related" }),
                  Object.assign({}, N.sw, { label: "Software / IT" })].slice(0, n);
    tierBars(rows, { slots: 3 });
    setHead(`Share of patents in the top 5 metros, the next 15 and everywhere else, ${SD.concentration.years.replace("-", "–")}`,
      `Manufacturing-related = main code flagged manufacturing (provisional flag). Software / IT = AI, computing and business IT subcategories. Shares of patents located in metro or micro areas (${pct(SD.concentration.metro_share, 1)} of US patents).`,
      PATENT_SOURCE());
  }

  function drawCET(N) {
    const rows = N.cet.map(r => Object.assign({}, r, { label: r.kind === "subcategory" ? "Semiconductors" : r.name.replace("Human-machine interfaces / XR", "AR/VR & interfaces") }));
    const ok = rows.filter(r => !r.small).sort((a, b) => b.top5 - a.top5), small = rows.filter(r => r.small);
    tierBars(ok.concat(small), { ref: N.mf.top5, refLabel: `manufacturing-related, top 5 (${pct(N.mf.top5)})` });
    setHead(`Critical technologies: share of patents in the top 5 metros, ${SD.concentration.years.replace("-", "–")}`,
      `Strategic-tech tags come from patent codes (CPC rules) only; rare technologies (e.g. hypersonics) have too few patents to show (grey). Shares of patents in metro areas.`,
      PATENT_SOURCE());
  }

  function drawGain(i) {
    const c = SD.change.cells[i], M = SD.change.maps[c.code], W = SD.change.windows;
    const maxP = Math.max(...M.after), sizeref = 2 * maxP / (40 * 40);
    const others = M.names.map((n, j) => j).filter(j => M.names[j] !== c.name);
    const j0 = M.names.indexOf(c.name);
    const traces = [
      { type: "scattergeo", lat: others.map(j => M.lat[j]), lon: others.map(j => M.lon[j]), hoverinfo: "text",
        text: others.map(j => `${shortMetro(M.names[j])}: ${M.pts[j] >= 0 ? "+" : ""}${M.pts[j].toFixed(1)} pts (${num(M.after[j])} patents ${W.after})`),
        marker: { size: others.map(j => M.after[j]), sizemode: "area", sizeref, sizemin: 3, color: C.border, opacity: 0.55, line: { width: 0.5, color: "#fff" } }, showlegend: false },
      { type: "scattergeo", lat: [c.lat], lon: [c.lon], mode: "markers+text", text: [`${placeOnly(c.name)} ${c.pts >= 0 ? "+" : ""}${c.pts.toFixed(1)} pts`],
        textposition: c.lon < -100 ? "middle right" : "middle left", textfont: { family: "Poppins, sans-serif", size: 13, color: C.terra },
        hovertext: [`<b>${c.name}</b><br>${num(c.before)} → ${num(c.after)} patents`], hoverinfo: "text",
        marker: { size: [j0 >= 0 ? M.after[j0] : c.after], sizemode: "area", sizeref, sizemin: 8, color: C.terra, line: { width: 1.5, color: "#fff" } }, showlegend: false }];
    Plotly.react("st-chart", traces, baseLayout({ margin: { l: 0, r: 0, t: 0, b: 0 },
      geo: { scope: "usa", showland: true, landcolor: C.card, subunitcolor: "#fff", countrycolor: C.border, showlakes: false, bgcolor: "#fff" } }), CFG);
    setHead(`${c.label[0].toUpperCase() + c.label.slice(1)} patents: who gained share, ${W.before} vs. ${W.after}`,
      `Bubble = patents ${W.after}. ${W.before} vs. ${W.after} (filing years); places with fewer than ${SD.change.min_patents} patents in either period are left out.`,
      PATENT_SOURCE() + " Inventor location, each patent split among its inventors; main code.");
  }

  function sizeKey(maxP, sizeref) {   // nested circles, as on the dashboard map
    const step = Math.pow(10, Math.floor(Math.log10(maxP))), top = [5, 2, 1].map(k => k * step).find(v => v <= maxP) || step;
    const rad = v => Math.max(Math.sqrt(v / 2 / sizeref), 1.5), vals = [top];
    for (const v of [top / 10, top / 100]) if (v >= 1 && 2 * (rad(vals[vals.length - 1]) - rad(v)) >= 12) vals.push(v);
    const R = rad(vals[0]), w = 2 * R + 60, h = 2 * R + 4;
    const parts = vals.map(v => { const r = rad(v), cy = h - 2 - r, ty = h - 2 - 2 * r;
      return `<circle cx="${R + 1}" cy="${cy}" r="${r}" fill="none" stroke="${C.greySoft}"/>` +
        `<line x1="${R + 1}" y1="${ty}" x2="${2 * R + 8}" y2="${ty}" stroke="${C.border}"/>` +
        `<text x="${2 * R + 11}" y="${ty + 4}" font-family="Nunito, sans-serif" font-size="11" fill="${C.ink}">${v.toLocaleString("en-US")}</text>`; }).join("");
    el("st-sizekey").innerHTML = `<b>Patents</b><svg width="${w}" height="${h}">${parts}</svg>`;
    el("st-sizekey").hidden = false;
  }

  function drawColoc() {   // patent LQ (y) vs. production LQ (x); dotted lines at 1 split the four types
    const co = coloc(), CO = SD.colocation, show = co.show, m = d => Math.max(d.sp, d.sm);
    const pos = show.flatMap(d => [d.lqp, d.lqm]).filter(v => v > 0);
    const lo = Math.min(0.5, ...pos), hi = Math.max(2, ...pos), floor = lo / 1.6;
    const range = [Math.log10(floor) - 0.06, Math.log10(hi) + 0.12];
    const ticks = [0.01, 0.03, 0.1, 0.25, 0.5, 1, 2, 4, 10, 25, 50, 100, 250].filter(v => v > floor * 1.3 && v < hi * 1.3);
    const axisTicks = { tickvals: [floor].concat(ticks), ticktext: ["none"].concat(ticks.map(String)) };
    const maxP = Math.max(1, ...show.map(d => d.patents)), sizeref = 2 * maxP / Math.pow(narrow() ? 26 : 36, 2);
    const named = new Set([co.integ, co.inv, co.mak].filter(Boolean).map(d => d.name));
    show.slice().sort((a, b) => m(b) - m(a)).slice(0, narrow() ? 2 : 4).forEach(d => named.add(d.name));
    const X = d => d.lqm > 0 ? d.lqm : floor, Y = d => d.lqp > 0 ? d.lqp : floor;
    const traces = [0, 1, 2, 3].map(k => { const a = show.filter(d => d.typ === k).sort((x, y) => y.patents - x.patents);
      return { type: "scatter", mode: "markers", name: TYPE_LABEL[k], x: a.map(X), y: a.map(Y),
        marker: { size: a.map(d => Math.max(d.patents, 0.1)), sizemode: "area", sizeref, sizemin: 3, color: TYPE_COLOR[k], opacity: 0.8, line: { width: 0.6, color: "#fff" } },
        hovertext: a.map(d => `<b>${d.name}</b> · ${TYPE_LABEL[k].toLowerCase()}<br>` +
          `Patent LQ ${d.lqp > 0 ? d.lqp.toFixed(2) : "– (no patents)"} · production LQ ${d.lqm > 0 ? d.lqm.toFixed(2) : "– (no published plants)"}<br>` +
          `${pct(d.sp, 2)} of US patents (${num(d.patents)})<br>` + (d.estab > 0 ? `${pct(d.sm, 2)} of US establishments (${d.estab})` : "no published plants")),
        hoverinfo: "text", cliponaxis: false }; });
    const dot = { color: C.greySoft, width: 1, dash: "dot" };
    const q = (x, y, k, xa, ya) => ({ xref: "paper", yref: "paper", x, y, xanchor: xa, yanchor: ya, text: TYPE_LABEL[k], showarrow: false,
      font: { size: narrow() ? 10 : 11, color: TYPE_COLOR[k] }, bgcolor: "rgba(255,255,255,.8)" });
    Plotly.react("st-chart", traces, baseLayout({ showlegend: false, margin: { l: 56, r: 12, t: 10, b: 46 },
      xaxis: Object.assign({ type: "log", title: { text: "Production specialization (LQ)" }, range, zeroline: false }, axisTicks),
      yaxis: Object.assign({ type: "log", title: { text: "Patent specialization (LQ)" }, range, zeroline: false }, axisTicks),
      shapes: [{ type: "line", xref: "x", yref: "paper", x0: 1, x1: 1, y0: 0, y1: 1, line: dot },
               { type: "line", xref: "paper", yref: "y", x0: 0, x1: 1, y0: 1, y1: 1, line: dot }],
      annotations: [q(0.99, 0.99, 0, "right", "top"), q(0.01, 0.99, 1, "left", "top"), q(0.99, 0.01, 2, "right", "bottom"), q(0.01, 0.01, 3, "left", "bottom")]
        .concat(show.filter(d => named.has(d.name)).map(d => ({ x: Math.log10(X(d)), y: Math.log10(Y(d)), text: shortMetro(d.name), showarrow: false,
          yanchor: "bottom", yshift: Math.max(3, Math.sqrt(Math.max(d.patents, 0.1) / sizeref) / 2) + 1, font: { size: 10, color: C.ink } }))) }), CFG);
    setHead(`Batteries: patent vs. production specialization, metro areas · overlap index ${CO.overlap.toFixed(2)}`,
      `Bubble size = patents. Dotted lines: LQ = 1, the US average. Left edge: no published plants (Census doesn't publish small cells). Draft match between technologies and industries; plants counted by number of establishments, not size. Patents by inventor home, plants by address.`,
      `USPTO PatentsView (filing years ${CO.patent_years}); Census County Business Patterns (establishments, ${CO.production_years}); draft industry match.`, true);
    sizeKey(maxP, sizeref);
  }

  // ---------- scroll mechanics (IntersectionObserver, no library) ----------
  let N = null;
  function draw(step) {
    if (!SD) return;
    const map = { h1: () => drawCapex(N), h2: () => drawConstruction(N), h3: drawBuildout, s1a: () => drawTiers(1, N), s1b: () => drawTiers(2, N),
                  s1c: () => drawTiers(3, N), s2: () => drawCET(N), s3a: () => drawGain(0), s3b: () => drawGain(1), s3c: () => drawGain(2),
                  s3d: () => drawGain(3), s4: drawColoc };
    if (map[step]) map[step]();
    // methodology (i) buttons from the shared glossary (app/template.html): after the chart title and on axis titles
    const kind = step.replace(/[a-d]$/, "");
    const TERMS = { h1: ["capex"], h2: ["construction"], h3: ["patents"], s1: ["tiers", "mfg"], s2: ["tiers", "cet"],
                    s3: ["share_change", "why_years"], s4: ["lq_both", "types", "overlap", "production"] };
    const AXES = { s1: { x: "tiers" }, s2: { x: "tiers" }, s4: { x: "lq_both", y: "lq_both" } };
    if (typeof gi === "function") {
      el("st-chart-title").insertAdjacentHTML("beforeend", (TERMS[kind] || []).map(gi).join(""));
      axisInfo("st-chart", AXES[kind] || {});
      if (window.glossaryHideDetached) requestAnimationFrame(window.glossaryHideDetached);
    }
    // the caption is set after the chart: shrink the chart if it no longer fits above it
    const gd = el("st-chart"), h = gd.clientHeight;
    if (gd._fullLayout && gd._fullLayout.height > h + 4 && h >= 260) Plotly.relayout(gd, { height: h });
  }
  function activate(step, force) {
    if (step === current && !force) return;
    const kind = s => (s || "").replace(/[a-d]$/, "");
    const fade = !reduced() && current && kind(current) !== kind(step);
    current = step;
    document.querySelectorAll(".st-step").forEach(s => s.classList.toggle("is-active", s.dataset.step === step));
    const chart = el("st-chart");
    if (fade) { chart.classList.add("st-fading"); requestAnimationFrame(() => { draw(step); requestAnimationFrame(() => chart.classList.remove("st-fading")); }); }
    else draw(step);
  }
  let observer = null;
  function observe() {
    if (observer) observer.disconnect();
    observer = new IntersectionObserver(entries => {
      entries.forEach(e => { if (e.isIntersecting) activate(e.target.dataset.step); });
    }, { rootMargin: narrow() ? "-68% 0px -12% 0px" : "-45% 0px -45% 0px" });
    document.querySelectorAll(".st-step").forEach(s => observer.observe(s));
  }

  // ---------- dashboard state in the address, "Explore this" ----------
  function parseState(str) {
    const p = new URLSearchParams(str.replace(/^#/, "")), st = {};
    p.forEach((v, k) => { st[k] = v; });
    return st;
  }
  function applyState(st) {
    const tab = st.tab || S.tab;
    if (st.techlevel && D.techs[st.techlevel]) { S.techLevel = st.techlevel; el("f-techlevel").value = st.techlevel; }
    if (st.counting === "main" || st.counting === "fractional") S.counting = st.counting;
    if (st.y0 && D.meta.years.indexOf(+st.y0) >= 0) { S.y0 = +st.y0; el("f-y0").value = S.y0; }
    if (st.y1 && D.meta.years.indexOf(+st.y1) >= 0) { S.y1 = +st.y1; el("f-y1").value = S.y1; }
    if (st.mfg && ["all", "yes", "yespartial", "weighted"].indexOf(st.mfg) >= 0) { S.mfg = st.mfg; el("f-mfg").value = st.mfg; }
    if (st.level && D.levels[st.level]) {
      if (TAB_LEVEL[tab]) { if (st.level !== "county") S[TAB_LEVEL[tab]] = st.level; }
      else { S.level = st.level; el("f-level").querySelectorAll("button").forEach(b => b.classList.toggle("on", b.dataset.v === st.level)); }
    }
    if (st.tech && TAB_TECH[tab]) S[TAB_TECH[tab]] = st.tech;
    if (st.region) { const i = D.levels[S.level].names.indexOf(st.region); if (i >= 0) S.region[S.level] = i; }
    const btn = document.querySelector(`#nav button[data-tab="${tab}"]`);
    if (btn) btn.click(); else render();
  }
  function writeHash(force) {
    const dash = el("dashboard");
    if (force !== true && (!dash || dash.getBoundingClientRect().top > window.innerHeight * 0.6)) return;   // only while the dashboard is in view
    const p = new URLSearchParams();
    p.set("tab", S.tab);
    const tk = TAB_TECH[S.tab]; if (tk && S[tk]) p.set("tech", S[tk]);
    if (S.tab !== "made") p.set("techlevel", S.techLevel);
    const lk = TAB_LEVEL[S.tab]; p.set("level", lk ? S[lk] : S.level);
    if (S.tab === "profile" && S.region[S.level] != null) p.set("region", D.levels[S.level].names[S.region[S.level]]);
    if (["map", "profile", "rank"].indexOf(S.tab) >= 0) { p.set("y0", S.y0); p.set("y1", S.y1); }
    if (S.mfg !== "all") p.set("mfg", S.mfg);
    if (S.counting !== "main" && S.techLevel !== "cet") p.set("counting", S.counting);
    lastHash = "#" + p.toString();
    history.replaceState(null, "", lastHash);
  }
  let lastHash = "";
  window.addEventListener("hashchange", () => {   // a pasted link on an open page
    if (!dashReady || location.hash === lastHash || !/(^#|&)tab=/.test(location.hash)) return;
    applyState(parseState(location.hash)); scrollToDash(); writeHash(true);
  });
  function scrollToDash(instant) {
    el("dashboard").scrollIntoView({ behavior: instant || reduced() ? "auto" : "smooth", block: "start" });
    if (instant) setTimeout(() => el("dashboard").scrollIntoView({ block: "start" }), 300);   // after the charts settle
  }
  function goDash(st) {
    if (dashReady) { applyState(st); writeHash(true); } else pending = st;
    scrollToDash();
  }

  window.STORY_DASH = function () {
    dashReady = true;
    window.DASH_READY_MS = Math.round(performance.now());
    el("st-dash-wait").hidden = true;
    const r0 = render;
    render = function () { const res = r0.apply(this, arguments); Promise.resolve(res).then(() => writeHash()); return res; };
    const fromHash = /(^#|&)tab=/.test(location.hash) ? parseState(location.hash) : null;
    if (pending || fromHash) { applyState(pending || fromHash); pending = null; scrollToDash(!!fromHash); writeHash(true); }
  };

  function wire() {
    document.addEventListener("click", e => {
      const b = e.target.closest("[data-explore]"); if (!b) return;
      e.preventDefault(); goDash(parseState(b.dataset.explore));
    });
    const all = SD.regions.state.map(n => [n, "state"]).concat(SD.regions.cbsa.map(n => [n, "cbsa"]));
    el("st-regions").innerHTML = all.map(([n]) => `<option value="${n.replace(/"/g, "&quot;")}">`).join("");
    const go = () => {
      const v = el("st-region").value.trim(), lc = v.toLowerCase(); if (!v) return;
      const hit = all.find(([n]) => n.toLowerCase() === lc) || all.find(([n]) => n.toLowerCase().startsWith(lc));
      el("st-msg").hidden = !!hit;
      if (!hit) { el("st-msg").textContent = `No state or metro area called "${v}". Try a state name, or a metro like "Pittsburgh, PA".`; return; }
      el("st-region").value = hit[0];
      goDash({ tab: "profile", level: hit[1], region: hit[0] });
    };
    el("st-go").onclick = go;
    el("st-region").addEventListener("keydown", e => { if (e.key === "Enter") go(); });
    el("st-region").addEventListener("change", () => { if (all.some(([n]) => n === el("st-region").value)) go(); });
    let w = window.innerWidth;
    window.addEventListener("resize", () => {
      if (Math.abs(window.innerWidth - w) < 2) return;   // ignore phone address-bar height changes
      w = window.innerWidth; observe(); if (current) draw(current);
    });
  }

  async function start() {
    try {
      SD = await unpack("story-b64");
      if (typeof glossaryInit === "function" && SD.glossary) { glossaryInit(SD.glossary); glossaryFill(document.getElementById("story")); }
      N = numbers();
      fillTexts(N);
      wire();
      activate("h1", true);
      observe();
      window.STORY_SHOWN_MS = Math.round(performance.now());   // for the load-time check
      // story.html?shot=<step> opens the page at that step (used for the screenshots in app/screenshots/story/)
      const shot = new URLSearchParams(location.search).get("shot");
      const target = shot === "find" ? el("st-find") : shot && document.querySelector(`[data-step="${shot}"]`);
      if (target) { target.scrollIntoView({ block: shot === "find" ? "start" : "center" }); if (shot !== "find") activate(shot, true); }
    } catch (err) {
      console.error("story:", err);
    } finally {
      // let the story paint, then the dashboard unpacks its (much larger) data
      // (timer fallback: requestAnimationFrame doesn't fire in background tabs)
      requestAnimationFrame(() => setTimeout(readyResolve, 60));
      setTimeout(readyResolve, 400);
    }
  }
  start();
})();

# ruff: noqa: E501  # Embedded HTML/CSS/JS template
"""Static page for ``pumpgrok dashboard``. Offline: no fonts, scripts or images are fetched.

Palette follows the validated data-viz reference: equity blue, outcome order
rug red / died blue / graduated aqua (red and aqua never adjacent), sequential blue
for the catch board, separate dark-mode steps.
"""

PAGE = r"""<!DOCTYPE html>
<html lang="en">
<head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<title>PumpGrok paper desk</title>
<style>
:root {
  color-scheme: light;
  --page: #eef1f4; --surface: #ffffff; --ink: #191919; --ink-2: #5b6470;
  --grid: #e3e7ec; --axis: #c2c7ce; --ring: rgba(11,11,11,0.10);
  --equity: #257de0; --dd: #ec4647;
  --rug: #ec4647; --died: #257de0; --grad: #00b894;
  --up: #006c10; --down: #b42a2b;
  --seq-0: #f3f6f9; --seq-1: #cce3fd; --seq-2: #9dc8f7; --seq-3: #6aabf1;
  --seq-4: #338ced; --seq-5: #2370cd; --seq-6: #1757ac; --seq-7: #0e3d7e;
  --focus: #1757ac;
}
@media (prefers-color-scheme: dark) {
  :root:where(:not([data-theme="light"])) {
    color-scheme: dark;
    --page: #0f1114; --surface: #191919; --ink: #efefef; --ink-2: #9ca3ad;
    --grid: #2b2f34; --axis: #474b51; --ring: rgba(255,255,255,0.10);
    --equity: #338ced; --dd: #eb6263;
    --rug: #eb6263; --died: #338ced; --grad: #00a888;
    --up: #53c556; --down: #f08080;
    --seq-0: #1f2226; --seq-1: #0e3d7e; --seq-2: #0f4a96; --seq-3: #1757ac;
    --seq-4: #1b64be; --seq-5: #2370cd; --seq-6: #338ced; --seq-7: #6aabf1;
    --focus: #84b9f3;
  }
}
:root[data-theme="dark"] {
  color-scheme: dark;
  --page: #0f1114; --surface: #191919; --ink: #efefef; --ink-2: #9ca3ad;
  --grid: #2b2f34; --axis: #474b51; --ring: rgba(255,255,255,0.10);
  --equity: #338ced; --dd: #eb6263;
  --rug: #eb6263; --died: #338ced; --grad: #00a888;
  --up: #53c556; --down: #f08080;
  --seq-0: #1f2226; --seq-1: #0e3d7e; --seq-2: #0f4a96; --seq-3: #1757ac;
  --seq-4: #1b64be; --seq-5: #2370cd; --seq-6: #338ced; --seq-7: #6aabf1;
  --focus: #84b9f3;
}
* { box-sizing: border-box; }
body {
  margin: 0; background: var(--page); color: var(--ink);
  font: 15px/1.5 system-ui, -apple-system, "Segoe UI", sans-serif;
}
main { max-width: 1040px; margin: 0 auto; padding: 32px 20px 64px; }
header.top { display: flex; flex-wrap: wrap; gap: 8px 24px; align-items: baseline; justify-content: space-between; }
header.top h1 { font-size: 17px; font-weight: 600; margin: 0; }
header.top p { margin: 0; color: var(--ink-2); font-size: 13px; }
.paper-flag { display: inline-block; padding: 1px 8px; border-radius: 10px; background: var(--seq-1); color: var(--ink); font-size: 12px; margin-left: 8px; vertical-align: 2px; }
:root[data-theme="dark"] .paper-flag { color: #efefef; }
button.theme { font: inherit; font-size: 13px; color: var(--ink-2); background: none; border: 1px solid var(--axis); border-radius: 6px; padding: 2px 10px; cursor: pointer; }
.hero { margin: 28px 0 8px; }
.hero .label { color: var(--ink-2); font-size: 14px; margin: 0; }
.hero .figure { font-size: 56px; font-weight: 600; line-height: 1.1; margin: 2px 0 4px; letter-spacing: -0.01em; }
.hero .figure small { font-size: 22px; font-weight: 500; color: var(--ink-2); margin-left: 6px; }
.hero .delta { font-size: 15px; margin: 0; }
.delta.up { color: var(--up); } .delta.down { color: var(--down); }
.stats { display: flex; flex-wrap: wrap; gap: 4px 36px; margin: 18px 0 0; padding: 0; list-style: none; }
.stats li { min-width: 120px; }
.stats .k { color: var(--ink-2); font-size: 13px; display: block; }
.stats .v { font-size: 18px; font-weight: 600; }
section.panel { background: var(--surface); border-radius: 10px; padding: 20px 22px 16px; margin-top: 22px; box-shadow: 0 0 0 1px var(--ring); }
section.panel h2 { font-size: 16px; font-weight: 600; margin: 0 0 2px; }
section.panel .sub { color: var(--ink-2); font-size: 13px; margin: 0 0 14px; max-width: 72ch; }
.chart { position: relative; width: 100%; }
.chart svg { display: block; width: 100%; overflow: visible; }
.chart text { fill: var(--ink-2); font-size: 11px; font-variant-numeric: tabular-nums; }
.chart .grid line { stroke: var(--grid); stroke-width: 1; }
.chart .base { stroke: var(--axis); stroke-width: 1; }
.chart .end-label { fill: var(--ink); font-size: 12px; font-weight: 600; }
.chart .hair { stroke: var(--axis); stroke-width: 1; }
.chart:focus-visible, .cell:focus-visible, .seg:focus-visible { outline: 2px solid var(--focus); outline-offset: 2px; }
.tip { position: absolute; pointer-events: none; background: var(--surface); color: var(--ink); box-shadow: 0 0 0 1px var(--ring), 0 6px 18px rgba(0,0,0,0.12); border-radius: 8px; padding: 8px 10px; font-size: 12px; min-width: 140px; display: none; z-index: 2; }
.tip .when { color: var(--ink-2); margin-bottom: 4px; }
.tip .row { display: flex; align-items: center; gap: 8px; }
.tip .row b { font-size: 14px; font-variant-numeric: tabular-nums; }
.tip .key { width: 12px; height: 2px; border-radius: 1px; flex: none; }
.legend { display: flex; flex-wrap: wrap; gap: 4px 18px; margin: 0 0 10px; padding: 0; list-style: none; font-size: 13px; color: var(--ink-2); }
.legend li { display: flex; align-items: center; gap: 6px; }
.legend .sw { width: 10px; height: 10px; border-radius: 2px; }
.legend .ln { width: 14px; height: 2px; border-radius: 1px; }
details { margin-top: 10px; font-size: 13px; }
details summary { cursor: pointer; color: var(--ink-2); }
table { border-collapse: collapse; width: 100%; margin-top: 8px; font-size: 13px; }
th, td { text-align: left; padding: 6px 10px 6px 0; border-bottom: 1px solid var(--grid); }
th { color: var(--ink-2); font-weight: 500; }
td.num, th.num { text-align: right; font-variant-numeric: tabular-nums; }
td.mono { font-family: ui-monospace, SFMono-Regular, Menlo, monospace; font-size: 12px; }
.empty { color: var(--ink-2); margin: 6px 0 4px; }
.empty code { background: var(--page); padding: 1px 6px; border-radius: 4px; font-size: 12px; color: var(--ink); }
.verdict-line { font-size: 15px; margin: 0 0 16px; max-width: 72ch; }
.board { display: grid; grid-template-columns: minmax(84px, auto) repeat(3, minmax(92px, 1fr)); gap: 4px; max-width: 640px; }
.board .h { font-size: 13px; color: var(--ink-2); padding: 4px 6px; display: flex; align-items: end; }
.board .rh { justify-content: flex-start; align-items: center; }
.cell { border-radius: 6px; min-height: 62px; padding: 8px 10px; display: flex; flex-direction: column; justify-content: space-between; color: var(--ink); }
.cell .n { font-size: 22px; font-weight: 600; line-height: 1; }
.cell .tag { font-size: 12px; }
.cell.dark-fill { color: #ffffff; }
.cell.light-fill { color: #0b0b0b; }
.scroll { overflow-x: auto; }
.rules { display: grid; gap: 12px; margin-top: 4px; }
.rule { display: grid; grid-template-columns: minmax(150px, 210px) 1fr minmax(70px, auto); gap: 14px; align-items: center; }
.rule .name { font-size: 13px; font-weight: 600; }
.rule .name span { display: block; font-weight: 400; color: var(--ink-2); font-size: 12px; }
.rule .count { font-size: 13px; color: var(--ink-2); text-align: right; font-variant-numeric: tabular-nums; }
.bar { display: flex; gap: 2px; height: 10px; }
.seg { height: 100%; border-radius: 5px; }
footer { color: var(--ink-2); font-size: 12px; margin-top: 28px; max-width: 72ch; }
@media (max-width: 640px) {
  .hero .figure { font-size: 44px; }
  .rule { grid-template-columns: 1fr auto; }
  .rule .bar { grid-column: 1 / -1; grid-row: 2; }
}
@media (prefers-reduced-motion: reduce) { * { transition: none !important; } }
</style>
</head>
<body>
<main>
<header class="top">
  <h1>PumpGrok desk<span class="paper-flag">paper only</span></h1>
  <p id="generated"></p>
  <button class="theme" type="button" id="theme">Switch to dark</button>
</header>

<div class="hero" id="hero">
  <p class="label">Paper equity</p>
  <p class="figure" id="equity-now"></p>
  <p class="delta" id="equity-delta"></p>
  <ul class="stats" id="stats"></ul>
</div>

<section class="panel" aria-labelledby="h-equity">
  <h2 id="h-equity">Equity over time</h2>
  <p class="sub">Simulated equity in SOL after every fill and mark-to-market.</p>
  <div class="empty" id="desk-empty" hidden>No paper trades yet. Record some with
    <code>pumpgrok run --mode paper --serve --replay tests/fixtures/replay/smoke</code>
    or a live-paper session, then rebuild this page.</div>
  <div class="chart" id="equity-chart" tabindex="0" aria-label="Equity line chart"></div>
  <h2 style="margin-top:18px">Drawdown from peak</h2>
  <p class="sub">How far equity sat below its running high. The risk desk halts new entries at its drawdown limit.</p>
  <div class="chart" id="dd-chart" tabindex="0" aria-label="Drawdown chart"></div>
  <details><summary>Show equity table</summary><table id="equity-table"></table></details>
</section>

<section class="panel" aria-labelledby="h-trades">
  <h2 id="h-trades">Closed trades</h2>
  <p class="sub">Newest first, up to 50. P/L is net of the fees the ledger recorded.</p>
  <div class="scroll"><table id="trades-table"></table></div>
</section>

<section class="panel" aria-labelledby="h-rules">
  <h2 id="h-rules">Do the rug rules work?</h2>
  <p class="sub">Every token the desk scored is saved as it looked at decision time, then labelled a day later:
    rugged (the dev sold half or more), graduated (the curve completed) or died. Hindsight never feeds the score.</p>
  <div class="empty" id="rules-empty" hidden>No labelled decisions yet. Turn on forensics
    (<code>PUMPGROK_FORENSICS__ENABLED=true</code>), let the desk score tokens, then run
    <code>pumpgrok forensics label</code> after a day.</div>
  <p class="verdict-line" id="rules-line"></p>
  <div class="board" id="board" role="table" aria-label="Verdict by outcome"></div>
  <details><summary>Show verdict by outcome table</summary><table id="board-table"></table></details>
</section>

<section class="panel" aria-labelledby="h-hits">
  <h2 id="h-hits">What each kill rule caught</h2>
  <p class="sub">Outcomes of the tokens each hard kill fired on. A rule that fires on graduates is costing winners.</p>
  <ul class="legend" id="hits-legend"></ul>
  <div class="rules" id="hits"></div>
  <details><summary>Show rule table</summary><table id="hits-table"></table></details>
</section>

<section class="panel" aria-labelledby="h-sweep">
  <h2 id="h-sweep">Where to set the pass score</h2>
  <p class="sub">For tokens no hard kill stopped: how many rugs and graduates would pass at each trust-score line. The dotted line is today's setting.</p>
  <ul class="legend" id="sweep-legend"></ul>
  <div class="chart" id="sweep-chart" tabindex="0" aria-label="Pass score sweep chart"></div>
  <details><summary>Show sweep table</summary><table id="sweep-table"></table></details>
</section>

<footer id="foot">Built from the read-only paper ledger and var/forensics logs. Lower rug odds are not zero rug odds:
  a careful creator can start from a fresh wallet. Nothing on this page places or signs a trade.</footer>
</main>

<script type="application/json" id="desk-data">__DESK_DATA__</script>
<script>
(() => {
  "use strict";
  const D = JSON.parse(document.getElementById("desk-data").textContent);
  const NS = "http://www.w3.org/2000/svg";
  const css = (n) => getComputedStyle(document.documentElement).getPropertyValue(n).trim();
  const el = (tag, attrs = {}, text) => {
    const e = document.createElement(tag);
    for (const [k, v] of Object.entries(attrs)) e.setAttribute(k, v);
    if (text !== undefined) e.textContent = text;
    return e;
  };
  const sv = (tag, attrs = {}) => {
    const e = document.createElementNS(NS, tag);
    for (const [k, v] of Object.entries(attrs)) e.setAttribute(k, v);
    return e;
  };
  const pct = (s) => (s === null || s === undefined ? "n/a" : (Number(s) * 100).toFixed(0) + "%");
  const fmtSol = (s) => Number(s).toFixed(4);
  const when = (t) => t.replace("T", " ").replace("Z", " UTC").slice(0, 20);

  // # Theme
  const root = document.documentElement;
  const themeBtn = document.getElementById("theme");
  const isDark = () => root.dataset.theme ? root.dataset.theme === "dark" : matchMedia("(prefers-color-scheme: dark)").matches;
  const syncBtn = () => { themeBtn.textContent = isDark() ? "Switch to light" : "Switch to dark"; };
  themeBtn.addEventListener("click", () => { root.dataset.theme = isDark() ? "light" : "dark"; syncBtn(); drawAll(); });
  syncBtn();

  // # Table helper
  function fillTable(table, head, rows, numeric = []) {
    table.replaceChildren();
    const tr = el("tr");
    head.forEach((h, i) => tr.append(el("th", numeric.includes(i) ? { class: "num" } : {}, h)));
    const thead = el("thead"); thead.append(tr); table.append(thead);
    const tb = el("tbody");
    rows.forEach((r) => {
      const row = el("tr");
      r.forEach((c, i) => {
        const mint = i === 1 && head[1] === "Mint";
        const td = el("td", numeric.includes(i) ? { class: "num" } : mint ? { class: "mono", title: String(c) } : {},
          mint && String(c).length > 12 ? String(c).slice(0, 4) + "..." + String(c).slice(-4) : String(c));
        row.append(td);
      });
      tb.append(row);
    });
    table.append(tb);
  }

  // # Line chart with crosshair
  function lineChart(host, opts) {
    host.replaceChildren();
    const W = Math.max(280, host.clientWidth), H = opts.height || 220;
    const m = { l: 52, r: opts.endLabels ? 96 : 16, t: 10, b: 26 };
    const xs = opts.x, n = xs.length;
    if (!n) return;
    const all = opts.series.flatMap((s) => s.values);
    let lo = Math.min(...all, opts.floor ?? Infinity), hi = Math.max(...all, opts.ceil ?? -Infinity);
    if (lo === hi) { lo -= 1; hi += 1; }
    const step = niceStep((hi - lo) / 4);
    lo = Math.floor(lo / step) * step; hi = Math.ceil(hi / step) * step;
    const X = (i) => m.l + (n === 1 ? (W - m.l - m.r) / 2 : (i * (W - m.l - m.r)) / (n - 1));
    const Y = (v) => m.t + ((hi - v) * (H - m.t - m.b)) / (hi - lo);
    const svg = sv("svg", { viewBox: `0 0 ${W} ${H}`, height: H, role: "img", "aria-label": opts.label });
    const g = sv("g", { class: "grid" });
    for (let v = lo; v <= hi + step / 2; v += step) {
      g.append(sv("line", { x1: m.l, x2: W - m.r, y1: Y(v), y2: Y(v) }));
      const t = sv("text", { x: m.l - 8, y: Y(v) + 4, "text-anchor": "end" }); t.textContent = opts.yFmt(v); svg.append(t);
    }
    svg.prepend(g);
    svg.append(sv("line", { class: "base", x1: m.l, x2: W - m.r, y1: Y(Math.max(lo, Math.min(hi, opts.baseline ?? lo))), y2: Y(Math.max(lo, Math.min(hi, opts.baseline ?? lo))) }));
    // # X ticks: never repeat a label
    const ticks = Math.min(n, Math.max(2, Math.floor((W - m.l - m.r) / 110)));
    let prevTick = null;
    for (let k = 0; k < ticks; k++) {
      const i = ticks === 1 ? 0 : Math.round((k * (n - 1)) / (ticks - 1));
      const label = opts.xFmt(xs[i]);
      if (label === prevTick) continue;
      prevTick = label;
      const t = sv("text", { x: X(i), y: H - 6, "text-anchor": k === 0 ? "start" : k === ticks - 1 ? "end" : "middle" });
      t.textContent = label; svg.append(t);
    }
    // # End labels only when they cannot collide; the legend carries identity otherwise
    const ends = opts.series.map((s) => Y(s.values[n - 1])).sort((a, b) => a - b);
    const roomy = ends.every((y, i) => i === 0 || y - ends[i - 1] >= 18);
    opts.series.forEach((s) => {
      const color = css(s.color);
      const d = s.values.map((v, i) => `${i ? "L" : "M"}${X(i).toFixed(1)},${Y(v).toFixed(1)}`).join("");
      if (s.area) {
        const base = Y(Math.max(lo, Math.min(hi, opts.baseline ?? lo)));
        svg.append(sv("path", { d: `${d}L${X(n - 1)},${base}L${X(0)},${base}Z`, fill: color, "fill-opacity": "0.10" }));
      }
      svg.append(sv("path", { d, fill: "none", stroke: color, "stroke-width": 2, "stroke-linejoin": "round", "stroke-linecap": "round" }));
      const li = n - 1;
      svg.append(sv("circle", { cx: X(li), cy: Y(s.values[li]), r: 4, fill: color, stroke: css("--surface"), "stroke-width": 2 }));
      if (opts.endLabels && roomy) {
        const t = sv("text", { class: "end-label", x: X(li) + 10, y: Y(s.values[li]) + 4 }); t.textContent = s.name; svg.append(t);
      }
    });
    if (opts.marker !== undefined) {
      const mi = xs.indexOf(opts.marker);
      if (mi >= 0) svg.append(sv("line", { x1: X(mi), x2: X(mi), y1: m.t, y2: H - m.b, stroke: css("--ink-2"), "stroke-dasharray": "2 4", "stroke-width": 1 }));
    }
    const hair = sv("line", { class: "hair", y1: m.t, y2: H - m.b, visibility: "hidden" });
    svg.append(hair);
    host.append(svg);
    const tip = el("div", { class: "tip", role: "status" }); host.append(tip);
    let cur = -1;
    const show = (i) => {
      cur = Math.max(0, Math.min(n - 1, i));
      hair.setAttribute("x1", X(cur)); hair.setAttribute("x2", X(cur)); hair.setAttribute("visibility", "visible");
      tip.replaceChildren(el("div", { class: "when" }, opts.tipX(xs[cur])));
      opts.series.forEach((s) => {
        const r = el("div", { class: "row" });
        const key = el("span", { class: "key" }); key.style.background = css(s.color);
        r.append(key, el("b", {}, opts.tipFmt(s.values[cur])), el("span", {}, s.name));
        tip.append(r);
      });
      tip.style.display = "block";
      const left = Math.min(W - tip.offsetWidth - 4, Math.max(0, X(cur) + 12));
      tip.style.left = left + "px"; tip.style.top = "8px";
    };
    const hide = () => { hair.setAttribute("visibility", "hidden"); tip.style.display = "none"; };
    svg.addEventListener("pointermove", (e) => {
      const r = svg.getBoundingClientRect(), px = ((e.clientX - r.left) * W) / r.width;
      show(n === 1 ? 0 : Math.round(((px - m.l) * (n - 1)) / (W - m.l - m.r)));
    });
    svg.addEventListener("pointerleave", hide);
    host.onfocus = () => show(cur < 0 ? n - 1 : cur);
    host.onblur = hide;
    host.onkeydown = (e) => {
      if (e.key === "ArrowLeft") { show(cur - 1); e.preventDefault(); }
      if (e.key === "ArrowRight") { show(cur + 1); e.preventDefault(); }
    };
  }
  function niceStep(raw) {
    const p = Math.pow(10, Math.floor(Math.log10(raw || 1)));
    const f = raw / p;
    return (f <= 1 ? 1 : f <= 2 ? 2 : f <= 5 ? 5 : 10) * p;
  }

  // # Hero and stats
  const desk = D.desk;
  document.getElementById("generated").textContent = "Built " + when(D.generated_at);
  const fig = document.getElementById("equity-now");
  fig.textContent = fmtSol(desk.equity_sol);
  fig.append(el("small", {}, "SOL"));
  const delta = document.getElementById("equity-delta");
  const ch = Number(desk.change_pct);
  delta.textContent = (ch > 0 ? "Up " : ch < 0 ? "Down " : "Flat ") + Math.abs(ch).toFixed(2) + "% since the " + fmtSol(desk.initial_sol) + " SOL start";
  delta.className = "delta " + (ch > 0 ? "up" : ch < 0 ? "down" : "");
  const stats = [
    ["Realized P/L", fmtSol(desk.realized_sol) + " SOL"],
    ["Open P/L", fmtSol(desk.unrealized_sol) + " SOL"],
    ["Closed trades", String(desk.closed)],
    ["Win rate", pct(desk.win_rate)],
    ["Profit factor", desk.profit_factor === "n/a" ? "n/a" : Number(desk.profit_factor).toFixed(2)],
    ["Worst drawdown", desk.max_drawdown_pct + "%"],
  ];
  const ul = document.getElementById("stats");
  stats.forEach(([k, v]) => { const li = el("li"); li.append(el("span", { class: "k" }, k), el("span", { class: "v" }, v)); ul.append(li); });

  // # Desk tables
  document.getElementById("desk-empty").hidden = !desk.empty;
  fillTable(document.getElementById("equity-table"), ["Time", "Equity (SOL)", "Drawdown"],
    desk.equity.map((p, i) => [when(p.t), p.v, (Number(desk.drawdown[i].v) * 100).toFixed(2) + "%"]), [1, 2]);
  const tt = document.getElementById("trades-table");
  if (desk.trades.length) {
    fillTable(tt, ["Closed", "Mint", "Exit reason", "P/L (SOL)", "P/L %"],
      desk.trades.map((t) => [t.t.slice(5, 16).replace("T", " "), t.mint, t.reason.replace(/_/g, " "), t.pnl_sol, t.pnl_pct]), [3, 4]);
  } else {
    tt.replaceWith(el("p", { class: "empty" }, "No trades have closed yet."));
  }

  // # Rules
  const R = D.rules;
  const VERDICTS = [["KILL", "Killed"], ["BLIND", "Blind"], ["LOW_TRUST", "Low trust"], ["PASS", "Passed"]];
  const OUTCOMES = [["RUG", "Rugged", "--rug"], ["DIED", "Died", "--died"], ["GRADUATED", "Graduated", "--grad"]];
  document.getElementById("rules-empty").hidden = R.cases > 0;
  const total = (lab) => VERDICTS.reduce((a, [v]) => a + R.matrix[v][lab], 0);
  const passes = OUTCOMES.reduce((a, [o]) => a + R.matrix.PASS[o], 0);
  const line = document.getElementById("rules-line");
  if (R.cases) {
    line.textContent = `Caught ${R.matrix.KILL.RUG} of ${total("RUG")} rugs (${pct(R.rates.rug_catch_rate)}). ` +
      `Killed ${R.matrix.KILL.GRADUATED} of ${total("GRADUATED")} tokens that went on to graduate (${pct(R.rates.false_kill_rate)}). ` +
      `${R.matrix.PASS.RUG} of ${passes} passes later rugged (${pct(R.rates.pass_rug_rate)}).` +
      (R.pending ? ` ${R.pending} decision${R.pending === 1 ? " is" : "s are"} still waiting for a label.` : "");
  }

  function drawBoard() {
    const b = document.getElementById("board");
    b.replaceChildren();
    if (!R.cases) { b.hidden = true; return; }
    const max = Math.max(1, ...VERDICTS.flatMap(([v]) => OUTCOMES.map(([o]) => R.matrix[v][o])));
    b.append(el("div", { class: "h", role: "columnheader" }, ""));
    OUTCOMES.forEach(([, name]) => b.append(el("div", { class: "h", role: "columnheader" }, name)));
    VERDICTS.forEach(([v, vname]) => {
      b.append(el("div", { class: "h rh", role: "rowheader" }, vname));
      OUTCOMES.forEach(([o, oname]) => {
        const n = R.matrix[v][o];
        const step = n === 0 ? 0 : Math.max(1, Math.round((n / max) * 7));
        // # Ink by fill luminance: dark fills take white, light fills take near-black
        const whiteInk = isDark() ? step >= 1 && step <= 5 : step >= 4;
        const c = el("div", { class: "cell" + (whiteInk ? " dark-fill" : " light-fill"), role: "cell", tabindex: "0",
          "aria-label": `${vname}, ${oname}: ${n}` });
        c.style.background = css("--seq-" + step);
        c.append(el("span", { class: "n" }, String(n)));
        const tag = v === "KILL" && o === "RUG" ? "rugs caught" : v === "PASS" && o === "RUG" ? "rugs missed" :
          v === "KILL" && o === "GRADUATED" ? "winners lost" : "";
        c.append(el("span", { class: "tag" }, tag));
        b.append(c);
      });
    });
    fillTable(document.getElementById("board-table"), ["Verdict", ...OUTCOMES.map((o) => o[1])],
      VERDICTS.map(([v, name]) => [name, ...OUTCOMES.map(([o]) => R.matrix[v][o])]), [1, 2, 3]);
  }

  const RULE_TEXT = {
    PRIOR_DUMP: "Dev dumped an earlier token", SERIAL_LAUNCHER: "Many launches, mostly dead",
    RUGGER_LINK: "Linked to a flagged wallet", BUNDLED_LAUNCH: "Bundled launch", DEV_SELLING_NOW: "Dev already selling",
  };
  function legend(id, items, kind) {
    const lg = document.getElementById(id);
    lg.replaceChildren();
    items.forEach(([name, color]) => {
      const li = el("li"); const k = el("span", { class: kind }); k.style.background = css(color);
      li.append(k, el("span", {}, name)); lg.append(li);
    });
  }
  function drawHits() {
    const host = document.getElementById("hits");
    host.replaceChildren();
    if (!R.per_code.length) {
      host.append(el("p", { class: "empty" }, R.cases ? "No hard kill has fired on a labelled token yet." : "Waiting for labelled decisions."));
      document.getElementById("hits-legend").hidden = true;
      return;
    }
    legend("hits-legend", OUTCOMES.map(([, n, c]) => [n, c]), "sw");
    R.per_code.forEach((r) => {
      const row = el("div", { class: "rule" });
      const name = el("div", { class: "name" }, r.code);
      name.append(el("span", {}, RULE_TEXT[r.code] || ""));
      const bar = el("div", { class: "bar", role: "img",
        "aria-label": `${r.code}: ${OUTCOMES.map(([o, n]) => `${r[o]} ${n.toLowerCase()}`).join(", ")}` });
      OUTCOMES.forEach(([o, n, c]) => {
        if (!r[o]) return;
        const s = el("span", { class: "seg", tabindex: "0", title: `${n}: ${r[o]} of ${r.fires}` });
        s.style.flex = String(r[o]); s.style.background = css(c);
        bar.append(s);
      });
      row.append(name, bar, el("div", { class: "count" }, `${r.fires} fired`));
      host.append(row);
    });
    fillTable(document.getElementById("hits-table"), ["Rule", "Fired", ...OUTCOMES.map((o) => o[1])],
      R.per_code.map((r) => [r.code, r.fires, ...OUTCOMES.map(([o]) => r[o])]), [1, 2, 3, 4]);
  }

  function drawSweep() {
    const host = document.getElementById("sweep-chart");
    const scored = R.sweep.length && R.sweep[0].passed > 0;
    if (!scored) {
      host.replaceChildren(el("p", { class: "empty" }, "No scored tokens to sweep yet."));
      document.getElementById("sweep-legend").hidden = true;
      return;
    }
    legend("sweep-legend", [["Rugs that would pass", "--rug"], ["Graduates that would pass", "--grad"]], "ln");
    lineChart(host, {
      label: "Rugs and graduates passing at each pass score", height: 200, endLabels: true,
      x: R.sweep.map((r) => r.pass_score), marker: D.pass_score, floor: 0, baseline: 0,
      series: [
        { name: "Rugs", color: "--rug", values: R.sweep.map((r) => r.rugs_passed) },
        { name: "Graduates", color: "--grad", values: R.sweep.map((r) => r.graduated_passed) },
      ],
      yFmt: (v) => String(Math.round(v)), xFmt: (x) => "score " + x, tipX: (x) => "Pass score " + x, tipFmt: (v) => String(v),
    });
    fillTable(document.getElementById("sweep-table"), ["Pass score", "Passed", "Rugs", "Graduates", "Died"],
      R.sweep.map((r) => [r.pass_score, r.passed, r.rugs_passed, r.graduated_passed, r.died_passed]), [0, 1, 2, 3, 4]);
  }

  function drawDesk() {
    if (desk.empty) { ["equity-chart", "dd-chart"].forEach((id) => document.getElementById(id).replaceChildren()); return; }
    const x = desk.equity.map((p) => p.t);
    lineChart(document.getElementById("equity-chart"), {
      label: "Paper equity in SOL", height: 230, x,
      series: [{ name: "Equity", color: "--equity", values: desk.equity.map((p) => Number(p.v)) }],
      yFmt: (v) => v.toFixed(3), xFmt: (t) => t.slice(5, 10), tipX: when, tipFmt: (v) => v.toFixed(4) + " SOL",
    });
    lineChart(document.getElementById("dd-chart"), {
      label: "Drawdown percent", height: 130, x, ceil: 0, baseline: 0,
      series: [{ name: "Drawdown", color: "--dd", area: true, values: desk.drawdown.map((p) => Number(p.v) * 100) }],
      yFmt: (v) => v.toFixed(1) + "%", xFmt: (t) => t.slice(5, 10), tipX: when, tipFmt: (v) => v.toFixed(2) + "%",
    });
  }

  function drawAll() { drawDesk(); drawBoard(); drawHits(); drawSweep(); }
  drawAll();
  let rt; addEventListener("resize", () => { clearTimeout(rt); rt = setTimeout(drawAll, 120); });
  matchMedia("(prefers-color-scheme: dark)").addEventListener("change", () => { if (!root.dataset.theme) { syncBtn(); drawAll(); } });
})();
</script>
</body>
</html>
"""

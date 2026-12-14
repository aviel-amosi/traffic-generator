"use strict";
// Traffic Generator - the window. Talks to the app on 127.0.0.1 (JSON API + event stream).
// Text: English in the code, Hebrew through t() and i18n.js (static text is translated once at load).

const $ = (s, r = document) => r.querySelector(s);
const $$ = (s, r = document) => [...r.querySelectorAll(s)];
const esc = s => String(s ?? "").replace(/[&<>"]/g, c => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;" }[c]));
const ic = (id, extra = "") => `<svg ${extra}><use href="#${id}"/></svg>`;
const ltr = s => `<span class="ltr">${esc(s)}</span>`;
const STEPS = ["Connect", "Exchange", "Decide", "Apply", "Verify"];
const store = (k, v) => { try { localStorage.setItem(k, v); } catch { /* storage off */ } };
const stored = k => { try { return localStorage.getItem(k); } catch { return null; } };

const S = {
  page: "dashboard",
  status: null, config: null, lastRun: null, profile: "lan", target: null,
  sudo: false, iperf: { running: false }, job: null, connected: false,
  run: newRun(), start: newStart(), testUrl: "", frameUrl: "",
  configKey: "", hist: [], histSel: null, tool: "all",
  traffic: { adapter: "", speed: 0, hist: [] },
  railPref: stored("tg.rail") === "folded", topoKey: "",
};

function newRun(kind, profile, jobId) {
  return { kind, profile, jobId, steps: STEPS.map(() => "pending"), connected: null, state: null, decided: null,
           diffs: [], applied: null, uac: false, checks: [], result: null, ended: false, code: null, dry: kind === "preview" };
}
function newStart(jobId) {
  return { jobId, steps: { find: "pending", update: "pending", web: "pending", ip: "pending", browser: "pending", iperf: "pending" }, ended: false };
}

// ------------------------------------------------------------------ server calls
async function post(path, body = {}) {
  const r = await fetch(path, { method: "POST", headers: { "Content-Type": "application/json", "X-TG": "1" }, body: JSON.stringify(body) });
  let j = {};
  try { j = await r.json(); } catch { /* not JSON */ }
  if (!r.ok || j.ok === false) {
    const e = new Error(j.error || `HTTP ${r.status}`);
    e.data = j;
    throw e;
  }
  return j;
}
async function getJson(path) {
  const r = await fetch(path);
  if (!r.ok) throw new Error(`HTTP ${r.status}`);
  return r.json();
}
// acts: [[label, onclick], ...] buttons under the text (the toast then stays longer).
function toast(msg, kind = "", acts = null) {
  const el = document.createElement("div");
  el.className = "toast " + kind;
  el.textContent = msg;
  if (acts && acts.length) {
    const row = document.createElement("div");
    row.className = "acts";
    acts.forEach(([label, fn]) => {
      const b = document.createElement("button");
      b.textContent = label;
      b.onclick = () => { fn(); el.remove(); };
      row.appendChild(b);
    });
    el.appendChild(row);
  }
  $("#toasts").appendChild(el);
  const life = acts && acts.length ? 12000 : 4200;
  setTimeout(() => { el.style.opacity = "0"; el.style.transition = "opacity .4s"; }, life);
  setTimeout(() => el.remove(), life + 500);
}
const fail = e => toast(t(e.message || String(e)), "bad");

// ------------------------------------------------------------------ helpers on the profiles
const prof = name => S.config?.profiles?.[name];
const firstVia = side => (side?.routes?.[0]?.via) || "";
const isRf = p => !!p?.move_cables;
function hhmm(iso) { if (!iso) return ""; const d = new Date(iso); return isNaN(d) ? "" : d.toTimeString().slice(0, 5); }
const fmtRate = v => !(v >= 0) ? "-" : v >= 100 ? v.toFixed(0) : v >= 10 ? v.toFixed(1) : v.toFixed(2);
const fmtMs = v => v === undefined || v === null ? "-" : v < 0 ? "—" : v < 1 ? "<1" : String(Math.round(v));
const fmtSpeed = m => !m ? "-" : m >= 1000 ? (m / 1000) + " Gb/s" : m + " Mb/s";

// ------------------------------------------------------------------ theme, language, rail
const isLight = () => document.documentElement.dataset.theme === "light";
function renderTools() {
  $("#themeBtn").innerHTML = ic(isLight() ? "i-moon" : "i-sun");
  $("#themeBtn").title = t(isLight() ? "Dark background" : "Light background");
  $("#langBtn").textContent = HE_ON ? "EN" : "עב";
  $("#langBtn").title = HE_ON ? "English" : "עברית";
}
$("#themeBtn").onclick = () => {
  const light = !isLight();
  document.documentElement.dataset.theme = light ? "light" : "dark";
  store("tg.theme", light ? "light" : "dark");
  renderTools();
  ensureFrame();           // the test page follows the theme
};
$("#langBtn").onclick = () => {
  store("tg.lang", HE_ON ? "en" : "he");
  location.reload();       // every screen is built again in the other language; a running job is replayed from the app
};
function setFold(f) {
  $("#app").classList.toggle("folded", f);
  const txt = t(f ? "Open the menu" : "Fold the menu");
  $("#foldBtn").title = txt;
  $("#foldBtn .lbl").textContent = txt;
}
$("#foldBtn").onclick = () => {
  const f = !$("#app").classList.contains("folded");
  setFold(f);
  if (S.page !== "test") { S.railPref = f; store("tg.rail", f ? "folded" : "open"); }
};

// ------------------------------------------------------------------ navigation
const TITLES = {
  dashboard: ["Dashboard", "PC and Jetson at a glance"],
  network: ["Network", "Choose a profile, check its values, and set both sides"],
  test: ["Test", "iperf3 between this PC and the Jetson"],
  jetson: ["Jetson", "Deploy, sudo and SSH"],
  history: ["History", "Network setups, iperf tests and video sessions, with their logs"],
  video: ["Video", "The Jetson sends a file to this PC: the original next to what arrived, with live metrics"],
};
function setPage(name) {
  const was = S.page;
  S.page = name;
  $$("#nav button").forEach(b => b.classList.toggle("active", b.dataset.page === name));
  $$(".page").forEach(p => p.classList.toggle("active", p.id === "page-" + name));
  $("#pageTitle").textContent = t(TITLES[name][0]);
  $("#pageSub").textContent = t(TITLES[name][1]);
  $("#main").classList.toggle("testmode", name === "test");
  if (name === "test" && was !== "test") setFold(true);      // the test page gets the room; the menu opens again with its button
  if (name !== "test" && was === "test") setFold(S.railPref);
  if (name === "history") loadHistory();
  if (name === "test") ensureFrame();
  if (name === "video") { if (!V.loaded) loadVideoFiles(); else { renderVideoState(); renderVideoLive(); } }
}
$("#nav").addEventListener("click", e => { const b = e.target.closest("button"); if (b) setPage(b.dataset.page); });

// ------------------------------------------------------------------ status
function onStatus(st) {
  S.status = st;
  S.config = st.config || S.config;
  S.lastRun = st.lastRun || null;
  S.profile = st.profile || "lan";
  if (!S.target) S.target = S.profile;
  S.sudo = !!st.sudo;
  S.iperf = st.iperf || S.iperf;
  if (st.version) $("#ver").textContent = "v" + st.version;
  if (st.job) S.job = st.job;
  if (st.traffic) setTrafficInfo(st.traffic);
  renderTopo();
  renderChips();
  renderKpis();
  renderMini();
  renderDashSeg();
  renderLive();
  const key = JSON.stringify([S.config, S.profile, S.target, S.lastRun?.time]);
  if (key !== S.configKey) { S.configKey = key; renderProfileCards(); if (!S.run.kind) renderRun(); }
  renderButtons();
  renderStartChip();
}

function linkClass(v, unknown) { return unknown ? "unk" : v ? "ok" : "down"; }

function renderTopo() {
  const svg = $("#topo");
  const name = S.profile, p = prof(name);
  if (!p) { svg.innerHTML = ""; S.topoKey = ""; return; }
  const L = S.status?.links || {};
  const paused = !!L.paused;
  const mg = S.config.management || {};
  let h = "";
  const node = (cx, cy, sym, label, ip, sub, w = 170) => {
    const hh = w * 100 / 120;
    return `<g class="node"><circle class="halo" cx="${cx}" cy="${cy - 6}" r="${w * 0.72}"/>
      <use href="#${sym}" x="${cx - w / 2}" y="${cy - hh / 2 - 14}" width="${w}" height="${hh}"/>
      <text class="lbl" x="${cx}" y="${cy + hh / 2 + 12}" text-anchor="middle">${esc(label)}</text>
      <text class="ip" x="${cx}" y="${cy + hh / 2 + 32}" text-anchor="middle">${esc(ip)}</text>
      ${sub ? `<text class="note" x="${cx}" y="${cy + hh / 2 + 50}" text-anchor="middle">${esc(sub)}</text>` : ""}</g>`;
  };
  // label: text, then live parts (ids) that are filled in without building the picture again
  const link = (x1, x2, y, cls, label, extra = "", live = "") => {
    const mid = (x1 + x2) / 2;
    return `<path class="link base ${cls}" d="M${x1} ${y} H${x2}"/><path class="link ${cls} ${extra}" d="M${x1} ${y} H${x2}"/>
      ${label ? `<text class="note mid" x="${mid}" y="${y - (extra === "radio" ? 58 : 16)}" text-anchor="middle">${esc(label)}${live}</text>` : ""}`;
  };
  const say = (v, unknown, okText, badText) => t(unknown ? (paused ? "network setup running" : "not checked") : v ? okText : badText);
  // the current rate sits under the PC's link (the PC-GDT link is short), the latency on the link toward the Jetson
  // stacked (one line per direction) where the link is short
  const rateAt = (x, y, stacked) => stacked
    ? `<text class="rate" x="${x}" y="${y}" text-anchor="middle"><tspan id="topoRx" x="${x}"></tspan><tspan id="topoTx" x="${x}" dy="17"></tspan></text>`
    : `<text class="rate" id="topoRate" x="${x}" y="${y}" text-anchor="middle"></text>`;
  const rate = "";
  const lat = `<tspan class="rate" id="topoLat"></tspan>`;

  if (!isRf(p)) {
    const y = 128;
    const c = linkClass(L.lan, paused || L.lan === undefined);
    h += link(270, 830, y, c, t("Direct cable") + "  ·  " + say(L.lan, paused || L.lan === undefined, "answers", "no answer"), "", lat + rate);
    h += rateAt(550, y + 24);
    const m = linkClass(L.mgmt, paused || L.mgmt === undefined);
    h += `<path class="link mgmt ${m}" d="M270 ${y + 36} C 420 ${y + 72}, 680 ${y + 72}, 830 ${y + 36}"/>
      <text class="note" x="550" y="${y + 84}" text-anchor="middle">${esc(t("management"))} ${esc(mg.pc)} ↔ ${esc(mg.jetson)}  ·  ${esc(say(L.mgmt, paused || L.mgmt === undefined, "answers", "no answer"))}</text>`;
    h += node(170, 140, "ill-pc", "PC", `${p.pc.ip}/${p.pc.prefix}`, "");
    h += node(930, 140, "ill-jetson", "JETSON TX2", `${p.jetson.ip}/${p.jetson.prefix}`, L.web ? t("iperf_web page answers") : "");
  } else {
    const y = 124, unk = paused || L.gdt === undefined;
    const gdt = firstVia(p.pc), adtLan = firstVia(p.jetson);
    const cGdt = unk ? "unk" : L.gdt ? "ok" : "warn";
    const cRadio = linkClass(L.radio, paused || L.radio === undefined);
    h += link(178, 312, y, cGdt, say(L.gdt, unk, "answers", "no ping"), "", rate);
    h += rateAt(245, y + 26, true);
    h += link(448, 652, y, cRadio, t("radio") + "  ·  " + say(L.radio, paused || L.radio === undefined, "the Jetson answers", "no answer"), "radio", lat);
    // radio waves around the two modems
    const waves = (cx, dir) => [18, 30, 42].map((r, i) =>
      `<path class="wave w${i + 1} ${L.radio ? "" : "off"}" d="M${cx} ${y - r} A ${r} ${r} 0 0 ${dir} ${cx} ${y + r}"/>`).join("");
    h += waves(470, 1) + waves(630, 0);
    h += link(788, 922, y, L.radio ? "ok" : cRadio === "down" ? "unk" : cRadio, "");
    h += node(110, 136, "ill-pc", "PC", `${p.pc.ip}/${p.pc.prefix}`, "", 150);
    h += node(380, 136, "ill-modem", "GDT", gdt, t("ground modem"), 150);
    h += node(720, 136, "ill-modem", "ADT", p.adt_radio_ip || adtLan, p.adt_radio_ip ? t("radio · LAN {0}", adtLan) : t("air modem"), 150);
    h += node(990, 136, "ill-jetson", "JETSON TX2", `${p.jetson.ip}/${p.jetson.prefix}`, L.web ? t("iperf_web page answers") : "", 150);
  }
  if (h !== S.topoKey) { svg.innerHTML = h; S.topoKey = h; }   // the same picture is not built again (the animations keep running)
  renderTopoLive();
  $("#heroTitle").innerHTML = isRf(p)
    ? `${esc(t("Radio link"))}<small>${t("PC → GDT ≈ radio ≈ ADT → Jetson · the PC reaches the Jetson at {0}", ltr(p.adt_radio_ip || p.jetson.ip))}</small>`
    : `${esc(t("Direct cable"))}<small>${t("PC and Jetson on one cable · management {0}", ltr(mg.pc + " ↔ " + mg.jetson))}</small>`;
  $("#heroChips").innerHTML = `<span class="chip gold"><span class="dot"></span>${esc(t("Active profile"))} <b>${esc(name.toUpperCase())}</b></span>` +
    (paused ? `<span class="chip warn"><span class="spin"></span>${esc(t("Setup running"))}</span>` : "");
}
// The numbers on the link labels: rate every second, latency with the status.
function renderTopoLive() {
  const r = $("#topoRate"), l = $("#topoLat");
  const tr = S.traffic, last = tr.hist[tr.hist.length - 1];
  if (r) r.textContent = last ? `↓${fmtRate(last[0])} ↑${fmtRate(last[1])} Mb/s` : "";
  const rx = $("#topoRx"), tx = $("#topoTx");
  if (rx) rx.textContent = last ? `↓ ${fmtRate(last[0])}` : "";
  if (tx) tx.textContent = last ? `↑ ${fmtRate(last[1])}` : "";
  const ms = S.status?.links?.jetsonMs;
  if (l) l.textContent = ms !== undefined && ms >= 0 ? `  ·  ${fmtMs(ms)} ms` : "";
}

function verdictChip(lr) {
  if (!lr) return `<span class="chip">${esc(t("No setup yet"))}</span>`;
  const cls = lr.verify === "PASS" ? "ok" : "bad";
  return `<span class="chip ${cls}"><span class="dot"></span>${esc(lr.profile.toUpperCase())} ${esc(lr.verify)} · ${ltr(lr.time.slice(5))}</span>`;
}
function renderChips() {
  let h = verdictChip(S.lastRun);
  const ip = S.iperf;
  h += ip.running ? `<span class="chip ok"><span class="dot live"></span>iperf3 :${ip.port}</span>`
    : ip.external ? `<span class="chip warn"><span class="dot"></span>${esc(t(":{0} used by another program", ip.port))}</span>`
    : `<span class="chip"><span class="dot" style="color:var(--faint)"></span>${esc(t("iperf3 stopped"))}</span>`;
  const j = S.job;
  if (j && j.running) h = `<span class="chip gold job" id="jobChip"><span class="spin"></span>${esc(t(j.title))}</span>` + h;
  $("#topChips").innerHTML = h;
  const jc = $("#jobChip");
  if (jc) jc.onclick = () => setPage(j.kind === "start" ? "test" : j.kind === "deploy" ? "jetson" : "network");
}
function renderKpis() {
  const L = S.status?.links || {}, lr = S.lastRun, ip = S.iperf, p = prof(S.profile);
  const k = (key, val, sub, color) => `<div class="card kpi"><div class="k">${esc(t(key))}</div><div class="v"><span class="dot" style="color:${color}"></span>${val}</div><div class="s">${sub}</div></div>`;
  let h = "";
  h += lr ? k("Last setup", `${esc(lr.verify)} · ${esc(lr.profile.toUpperCase())}`, ltr(lr.time), lr.verify === "PASS" ? "var(--ok)" : "var(--bad)")
          : k("Last setup", esc(t("None yet")), esc(t("Run Setup network")), "var(--faint)");
  h += k("Jetson page", esc(t(L.web ? "Answers" : "Not answering")), L.web ? ltr(L.webUrl) : esc(t("iperf_web at {0}", (L.pageHost || "?") + ":8080")), L.web ? "var(--ok)" : "var(--bad)");
  h += k("iperf3 server", esc(t(ip.running ? "Listening" : ip.external ? "Port in use" : "Stopped")),
         esc(ip.running ? t("port {0} · since {1}", ip.port, hhmm(ip.since)) : ip.external ? t("another program holds {0}", ip.port) : t("Start server starts it")),
         ip.running ? "var(--ok)" : ip.external ? "var(--warn)" : "var(--faint)");
  if (isRf(p)) h += k("Management link", esc(t(L.mgmt ? "Answers" : "Off")), esc(t(L.mgmt ? "direct cable still connected" : "expected: the cables are on the modems")), L.mgmt ? "var(--ok)" : "var(--faint)");
  else h += k("Management link", esc(t(L.mgmt ? "Answers" : "No answer")), ltr(`${S.config?.management?.pc} ↔ ${S.config?.management?.jetson}`), L.mgmt ? "var(--ok)" : "var(--bad)");
  $("#kpis").innerHTML = h;
}
function renderMini() {
  const ip = S.iperf;
  $("#miniIperf").innerHTML = `<span class="dot ${ip.running ? "live" : ""}" style="color:${ip.running ? "var(--ok)" : "var(--faint)"}" title="${esc(t(ip.running ? "iperf3 server listening" : "iperf3 server stopped"))}"></span><span class="txt">${esc(ip.running ? t("iperf3 server listening :{0}", ip.port) : t("iperf3 server stopped"))}</span>`;
  $("#miniSudo").innerHTML = `${ic("i-key", 'width="14" height="14"')}<span class="txt">${esc(t(S.sudo ? "sudo password kept for this session" : "sudo password not set"))}</span>`;
  $("#miniSudo").style.color = S.sudo ? "var(--gold2)" : "";
  $("#miniConn").innerHTML = `<span class="dot" style="color:${S.connected ? "var(--ok)" : "var(--bad)"}"></span><span class="txt">${esc(t(S.connected ? "connected to the app" : "reconnecting..."))}</span>`;
  $("#sudoState").textContent = t(S.sudo ? "Kept for this session." : "Not set: you will be asked when it is needed.");
  $("#srvState").textContent = ip.running ? t("listening on {0}", ip.port) : t("stopped");
}
function renderDashSeg() {
  $$("#dashSeg button").forEach(b => b.classList.toggle("on", b.dataset.p === S.target));
  const p = prof(S.target);
  $("#dashSetupText").textContent = t(isRf(p)
    ? "RF: sets the radio addresses on both sides over the direct cable, then asks you to move the cables to the modems and runs the four link checks."
    : "LAN: sets the direct-cable addresses on both sides, removes leftovers of other profiles, and verifies the path both ways.");
}
function renderButtons() {
  const busy = !!(S.job && S.job.running);
  ["#dashRun", "#dashPreview", "#netRun", "#netPreview", "#dashStart", "#testStart"].forEach(s => { $(s).disabled = busy; });
  $$("[data-deploy]").forEach(b => { b.disabled = busy; });
  const netBusy = busy && (S.job.kind === "setup" || S.job.kind === "preview");
  $("#netCancel").style.display = netBusy ? "" : "none";
  $("#dashSetupState").textContent = netBusy ? t("running...") : "";
  $("#dashStartState").textContent = busy && S.job.kind === "start" ? t("starting...") : S.iperf.running ? t("server is running") : "";
}

// ------------------------------------------------------------------ live strip: traffic, latency, adapter
function setTrafficInfo(tr) {
  S.traffic.adapter = tr.adapter || "";
  S.traffic.speed = tr.speed || 0;
  if (Array.isArray(tr.history) && tr.history.length >= S.traffic.hist.length) S.traffic.hist = tr.history.slice(-60);
}
function onTraffic(e) {
  const tr = S.traffic;
  tr.adapter = e.adapter || "";
  tr.speed = e.speed || 0;
  tr.hist.push([e.rx, e.tx]);
  while (tr.hist.length > 60) tr.hist.shift();
  renderLive();
  renderTopoLive();
}
function niceMax(v) {
  const steps = [1, 2, 5, 10, 20, 50, 100, 200, 500, 1000, 2000, 5000, 10000];
  for (const s of steps) if (v <= s) return s;
  return Math.ceil(v / 10000) * 10000;
}
function renderLive() {
  const tr = S.traffic, h = tr.hist, last = h[h.length - 1] || [0, 0];
  const speed = tr.speed;
  $("#liveAdapter").textContent = tr.adapter ? "· " + tr.adapter : "";
  $("#liveRx").textContent = h.length ? fmtRate(last[0]) : "-";
  $("#liveTx").textContent = h.length ? fmtRate(last[1]) : "-";
  // sparkline: the newest sample at the right edge, 60 s wide
  const W = 600, H = 76, n = 60;
  const max = niceMax(Math.max(0.5, ...h.map(x => Math.max(x[0], x[1]))) * 1.1);
  const X = i => W - (h.length - 1 - i) * (W / (n - 1));
  const Y = v => H - 3 - Math.min(1, v / max) * (H - 8);
  let s = `<path class="gl" d="M0 ${Y(max / 2)} H${W}"/><path class="gl" d="M0 ${Y(0)} H${W}"/>`;
  if (h.length > 1) {
    const rx = h.map((x, i) => `${X(i).toFixed(1)} ${Y(x[0]).toFixed(1)}`);
    const tx = h.map((x, i) => `${X(i).toFixed(1)} ${Y(x[1]).toFixed(1)}`);
    s += `<path class="rxa" d="M${X(0).toFixed(1)} ${Y(0)} L${rx.join(" L")} L${W} ${Y(0)} Z"/>`;
    s += `<path class="txl" d="M${tx.join(" L")}"/><path class="rxl" d="M${rx.join(" L")}"/>`;
  }
  $("#spark").innerHTML = s;
  $("#sparkMax").textContent = t("scale {0} Mb/s", max);

  // latency
  const L = S.status?.links || {}, p = prof(S.profile);
  const by = { tcp: "TCP", ping: "ping", "ping-mgmt": t("ping · management") };
  const latRow = (label, ms, how) => `<div class="l"><span>${esc(label)}</span><b>${fmtMs(ms)}</b><span class="u">${ms >= 0 ? "ms" : ms === undefined ? "" : esc(t("no answer"))}</span>${how ? `<span class="by">${esc(how)}</span>` : ""}</div>`;
  let lat = "";
  if (isRf(p)) lat += latRow(t("PC → GDT"), L.gdtMs, "ping");
  lat += latRow(t("PC → Jetson"), L.jetsonMs, by[L.jetsonBy] || "");
  if (L.paused) lat = `<div class="faint">${esc(t("paused while the network setup runs"))}</div>`;
  $("#liveLat").innerHTML = lat;

  // adapter
  const use = speed ? Math.min(100, Math.max(last[0], last[1]) / speed * 100) : 0;
  $("#liveAdp").innerHTML = tr.adapter
    ? `<div class="l"><b>${esc(fmtSpeed(speed))}</b><span class="u">${esc(t("link"))}</span></div>
       <div class="bar"><i style="width:${use.toFixed(1)}%"></i></div>
       <div class="l"><span>${esc(t("{0}% of the link in use", use < 1 && use > 0 ? "<1" : use.toFixed(0)))}</span></div>`
    : `<div class="faint">${esc(t("No adapter with the profile's PC address"))}</div>`;
}

// ------------------------------------------------------------------ network page
function miniSvg(p) {
  if (!isRf(p)) return `<svg class="mini" viewBox="0 0 320 64"><use href="#ill-pc" x="6" y="0" width="74" height="62"/>
    <path d="M84 33H232" stroke="currentColor" stroke-width="1.6" stroke-dasharray="2 6" fill="none"/><use href="#ill-jetson" x="238" y="0" width="76" height="63"/></svg>`;
  return `<svg class="mini" viewBox="0 0 320 64"><use href="#ill-pc" x="0" y="4" width="62" height="52"/>
    <path d="M62 34H88" stroke="currentColor" stroke-width="1.6" fill="none"/><use href="#ill-modem" x="86" y="4" width="62" height="52"/>
    <path d="M150 34H172" stroke="currentColor" stroke-width="1.6" stroke-dasharray="3 5" fill="none"/>
    <path d="M155 26a10 10 0 0 1 0 16M167 26a10 10 0 0 0 0 16" stroke="currentColor" stroke-width="1.4" fill="none"/>
    <use href="#ill-modem" x="172" y="4" width="62" height="52"/><path d="M234 34H258" stroke="currentColor" stroke-width="1.6" fill="none"/>
    <use href="#ill-jetson" x="256" y="4" width="64" height="53"/></svg>`;
}
function renderProfileCards() {
  if (!S.config) return;
  const names = Object.keys(S.config.profiles);
  $("#profileCards").innerHTML = names.map(n => {
    const p = S.config.profiles[n];
    const rows = [["PC IP / mask", `${p.pc.ip}/${p.pc.prefix}`]];
    if (isRf(p)) rows.push(["PC gateway (GDT)", firstVia(p.pc)]);
    rows.push(["Jetson IP / mask", `${p.jetson.ip}/${p.jetson.prefix}`]);
    if (isRf(p)) rows.push(["Jetson gateway (ADT)", firstVia(p.jetson)], ["Jetson from the PC", p.adt_radio_ip || "-"]);
    const active = S.profile === n;
    return `<div class="card pcard ${S.target === n ? "sel" : ""}" data-p="${esc(n)}">
      <div class="top"><span class="nm">${esc(n.toUpperCase())}</span>
        ${active ? `<span class="chip gold" style="padding:2px 9px"><span class="dot"></span>${esc(t("active"))}</span>` : ""}
        ${p.confirmed === false ? `<span class="chip warn" style="padding:2px 9px">${esc(t("not confirmed"))}</span>` : ""}
        <span class="radio"></span></div>
      <div class="desc">${esc(t(p.description))}</div>${miniSvg(p)}
      <div class="vals">${rows.map(r => `<span class="k">${esc(t(r[0]))}</span><span class="v">${esc(r[1])}</span>`).join("")}</div>
      <div class="row" style="margin-top:14px"><button class="btn sm outline" data-edit="${esc(n)}">${ic("i-edit")}${esc(t("Edit values"))}</button></div>
    </div>`;
  }).join("") + `<div class="faint" style="font-size:12px;padding:0 6px">${esc(t("Values are saved in network_profiles.json. The routes are computed: the GDT is the PC's default gateway, and the Jetson reaches the PC's subnet through the ADT."))}</div>`;
}
$("#profileCards").addEventListener("click", e => {
  const ed = e.target.closest("[data-edit]");
  if (ed) { openEdit(ed.dataset.edit); return; }
  const c = e.target.closest(".pcard");
  if (c) { S.target = c.dataset.p; renderProfileCards(); renderDashSeg(); renderRun(); }
});
$("#dashSeg").addEventListener("click", e => {
  const b = e.target.closest("button");
  if (b) { S.target = b.dataset.p; renderDashSeg(); renderProfileCards(); renderRun(); }
});

function renderStepper(steps) {
  const done = steps.filter(s => s === "done").length;
  const activeIdx = steps.indexOf("active");
  const prog = Math.min(1, (activeIdx >= 0 ? activeIdx : done) / (STEPS.length - 1));
  $("#stepper").innerHTML = `<div class="track"><i style="width:${prog * 100}%"></i></div>` + STEPS.map((s, i) => {
    const st = steps[i];
    const inner = st === "done" ? ic("i-check") : st === "fail" ? ic("i-x") : i + 1;
    return `<div class="step ${st}"><div class="c">${inner}</div><div class="t">${esc(t(s))}</div></div>`;
  }).join("");
}
const fmtItems = a => (a && a.length) ? a.map(x => esc(String(x).replace(",", " via "))).join("<br>") : `<span class="faint">${esc(t("none"))}</span>`;
function sideBox(who, sym, rows) {
  return `<div class="side"><div class="who">${ic(sym)}${esc(t(who))}</div><div class="kv">${rows.map(r => `<span class="k">${esc(t(r[0]))}</span><span class="v">${r[1]}</span>`).join("")}</div></div>`;
}
function panel(n, title, body) { return `<div class="panel"><div class="ph"><span class="n">${n}</span>${title}</div>${body}</div>`; }
const yesNo = ok => ok ? `<span style="color:var(--ok)">${esc(t("yes"))}</span>` : `<span style="color:var(--bad)">${esc(t("no"))}</span>`;

function renderRun() {
  const r = S.run;
  const target = S.target || S.profile;
  if (!r.kind) {
    $("#runTitle").textContent = `${t("Network setup")} · ${String(target).toUpperCase()}`;
    $("#runChip").innerHTML = "";
    renderStepper(STEPS.map(() => "pending"));
    const lr = S.lastRun;
    $("#runPanels").innerHTML = `<div class="empty"><svg viewBox="0 0 120 100"><use href="#ill-modem"/></svg>
      <div class="t">${esc(t("Ready to set {0}", String(target).toUpperCase()))}</div>
      <div>${esc(t("Preview shows what would change, without changing anything. Run sets both sides and verifies."))}</div></div>` +
      (lr ? panel("✓", `${esc(t("Last run"))} · ${esc(lr.profile.toUpperCase())} · ${ltr(lr.time)}`,
        `<div class="checks">${(lr.checks || []).map(checkRow).join("")}</div>`) : "");
    return;
  }
  $("#runTitle").textContent = `${t(r.dry ? "Preview" : "Network setup")} · ${String(r.profile).toUpperCase()}`;
  $("#runChip").innerHTML = !r.ended ? `<span class="chip gold"><span class="spin"></span>${esc(t("running"))}</span>`
    : r.code === 0 ? `<span class="chip ok">${esc(t("finished"))}</span>` : `<span class="chip bad">${esc(t("stopped · exit {0}", r.code))}</span>`;
  renderStepper(r.steps);
  let h = "";
  if (r.connected) {
    const c = r.connected;
    h += panel(1, esc(t("Connect")), `<div class="row wrap" style="gap:18px"><span>${ic("i-cable", 'width="18" height="18" style="color:var(--gold)"')}</span>
      <span>${t("Jetson at {0}", `<b class="mono">${esc(c.via)}</b>`)} <span class="faint">(${esc(t(c.management ? "management address" : "LAN address - the management address is added in this run"))})</span></span>
      <span class="faint">${esc(t("PC adapter"))} <span class="mono">${esc(c.adapter)}</span> · ${esc(c.speed)}</span></div>`);
  }
  if (r.state) {
    const pc = r.state.pc, js = r.state.jetson;
    const ver = [js.iperfWeb && "iperf_web " + js.iperfWeb, js.videoStream && "video " + js.videoStream].filter(Boolean).join(", ");
    h += panel(2, esc(t("Exchange")), `<div class="sides">${
      sideBox("PC", "i-dash", [["Adapter", esc(pc.adapter)], ["Addresses", fmtItems(pc.addr)], ["Routes", fmtItems(pc.route)], ["Profile now", esc(pc.profile)]])}${
      sideBox("JETSON", "i-chip", [["Interface", `${esc(js.iface)} · ${esc(js.link)} · ${esc(js.speed)} Mb/s`], ["Addresses", fmtItems(js.addr)], ["Routes", fmtItems(js.route)],
        ["Profile now", esc(js.profile)], ["Installed", esc(ver || "-")],
        ["Clock", js.clockSkew > 60 ? `<span style="color:var(--warn)">${esc(t("off by {0} s - set in Apply", js.clockSkew))}</span>` : "OK"]])}</div>` +
      (r.state.last ? `<div class="faint" style="margin-top:10px;font-size:12.5px">${esc(t("Last run: {0}, {1}, verify {2}", r.state.last.profile.toUpperCase(), r.state.last.time, r.state.last.verify))}</div>` : ""));
  }
  if (r.decided) {
    const rows = [];
    r.diffs.forEach(d => {
      (d.del || []).forEach(x => rows.push(["del", d.side, t("address {0}  (leftover)", x)]));
      (d.delRoute || []).forEach(x => rows.push(["del", d.side, t("route {0}  (leftover)", x.replace(",", " via "))]));
      (d.add || []).forEach(x => rows.push(["add", d.side, t("address {0}", x)]));
      (d.addRoute || []).forEach(x => rows.push(["add", d.side, t("route {0}", x.replace(",", " via "))]));
    });
    h += panel(3, `${esc(t("Decide"))} · ${esc(r.decided.profile.toUpperCase())}`, `<div class="muted" style="margin-bottom:10px">${esc(t(r.decided.description))}</div>` +
      (r.diffs.length ? (rows.length ? `<div class="diff">${rows.map(x => `<div class="d ${x[0]}"><span class="op">${esc(t(x[0] === "add" ? "ADD" : "REMOVE"))}</span><span class="who">${esc(x[1])}</span><span class="what">${esc(x[2])}</span></div>`).join("")}</div>`
        : `<div class="row" style="color:var(--ok)">${ic("i-check", 'width="16" height="16"')}${esc(t("No change needed on either side"))}</div>`) : ""));
  }
  if (r.uac || r.applied) {
    let b = "";
    if (r.uac && !r.applied && !r.ended) b += `<div class="row" style="color:var(--gold2)"><span class="spin"></span>${esc(t("Confirm the Windows administrator prompt (UAC) for this PC's addresses and firewall."))}</div>`;
    if (r.applied) {
      const a = r.applied;
      b += `<div class="sides">${sideBox("PC NOW", "i-dash", [["Addresses", fmtItems(a.pc)], ["Routes", fmtItems(a.pcRoutes)], ["Matches", yesNo(a.pcOk)]])}${
        sideBox("JETSON NOW", "i-chip", [["Addresses", fmtItems(a.jetson)], ["Routes", fmtItems(a.jetsonRoutes)], ["Matches", yesNo(a.jetsonOk)]])}</div>`;
    }
    h += panel(4, esc(t("Apply")), b);
  }
  if (r.checks.length) h += panel(5, esc(t("Verify")), `<div class="checks">${r.checks.map(checkRow).join("")}</div>`);
  if (r.ended) {
    if (r.result) {
      const ok = r.result.verdict === "PASS";
      h += `<div class="result ${ok ? "PASS" : "FAIL"}"><div class="big">${esc(r.result.verdict)}</div>
        <div><div style="font-family:var(--head);letter-spacing:.1em">${esc(r.result.profile.toUpperCase())}</div><div class="faint" style="font-size:12.5px">${esc(t("Saved in last_run.json"))}</div></div>
        <div class="right">${ok ? `<button class="btn gold" data-act="start">${ic("i-play")}${esc(t("Start server"))}</button>` : `<button class="btn outline" data-act="history">${ic("i-hist")}${esc(t("Open the log"))}</button>`}</div></div>`;
    } else if (r.dry && r.code === 0) {
      h += `<div class="result DRY"><div class="big">${esc(t("PREVIEW"))}</div><div class="muted">${esc(t("Nothing was changed. Run the setup to apply these changes."))}</div>
        <div class="right"><button class="btn gold" data-act="run">${ic("i-play")}${esc(t("Run setup"))}</button></div></div>`;
    } else {
      h += `<div class="result FAIL"><div class="big">${esc(t("STOPPED"))}</div><div class="muted">${esc(t(r.failText || "The run did not finish. The details are in the output below."))}</div>
        <div class="right"><button class="btn outline" data-act="log">${esc(t("Show output"))}</button></div></div>`;
    }
  }
  $("#runPanels").innerHTML = h;
}
function checkRow(c) {
  const notes = c.notes || [];
  let detail = c.detail || "";
  if (!c.notes && detail.includes("; ")) { const parts = detail.split("; "); detail = parts.shift(); notes.push(...parts.map(x => ({ text: x }))); }
  return `<div class="check"><span><span class="badge ${esc(c.result)}">${esc(c.result)}</span></span><span class="nm">${esc(c.name)}</span>
    <span class="dt"><div>${esc(detail)}</div>${notes.map(n => `<div>${esc(n.text)}</div>`).join("")}</span></div>`;
}
$("#runPanels").addEventListener("click", e => {
  const b = e.target.closest("[data-act]");
  if (!b) return;
  const a = b.dataset.act;
  if (a === "start") startServer();
  if (a === "history") setPage("history");
  if (a === "run") startSetup(false);
  if (a === "log") $("#netLogBox").open = true;
});

function appendLog(el, ev) {
  const atBottom = el.scrollHeight - el.scrollTop - el.clientHeight < 40;
  const placeholder = el.querySelector(".i18n");
  if (placeholder) placeholder.remove();
  const line = document.createElement("div");
  line.className = ev.c || "";
  line.textContent = ev.t === "" ? " " : ev.t;
  el.appendChild(line);
  while (el.childElementCount > 3000) el.firstChild.remove();
  if (atBottom) el.scrollTop = el.scrollHeight;
}

function onNetEvent(e, replay) {
  const r = S.run;
  switch (e.type) {
    case "log": appendLog($("#netLog"), e); return;
    case "step":
      r.steps = r.steps.map((s, i) => i < e.n - 1 ? (s === "fail" ? s : "done") : i === e.n - 1 ? "active" : s);
      break;
    case "connected": r.connected = e; break;
    case "state": r.state = e; break;
    case "decided": r.decided = e; r.diffs = []; break;
    case "diff": r.diffs.push(e); break;
    case "uac": r.uac = true; break;
    case "applied": r.applied = e; break;
    case "check": r.checks.push({ name: e.name, result: e.result, detail: e.detail, notes: [] }); break;
    case "note": { const c = r.checks[r.checks.length - 1]; if (c) c.notes.push(e); break; }
    case "result": r.result = e; break;
    case "prompt": if (!replay) showPrompt(e); break;
    case "sudo_failed": if (!replay) toast(t("The Jetson did not accept the sudo password. Type it again on the next run."), "bad"); break;
    case "end": r.code = e.code; break;
    default: return;
  }
  if (!replay) renderRun();
}
function finishRun(job) {
  const r = S.run;
  if (r.jobId !== job.id) return;
  r.ended = true;
  if (r.code === null) r.code = job.exitCode;
  const ok = r.code === 0;
  r.steps = r.steps.map((s, i) => {
    if (s === "active") return ok ? "done" : "fail";
    if (r.dry && i >= 3 && s === "pending") return "skip";
    return s;
  });
  closePrompt();
  renderRun();
}

async function startSetup(dry) {
  const target = S.target || S.profile;
  if (!dry && !S.sudo) {
    const pw = await askPassword(t("Network setup changes the Jetson's addresses as root. Type the Jetson's sudo password."));
    if (pw === null) return;
    try { await post("/api/sudo", { password: pw }); } catch (e) { fail(e); return; }
  }
  try {
    const j = await post("/api/setup", { profile: target, dryRun: dry });
    S.run = newRun(dry ? "preview" : "setup", target, j.job.id);
    S.job = j.job;
    $("#netLog").innerHTML = "";
    setPage("network");
    renderRun();
    renderButtons();
  } catch (e) { fail(e); }
}
$("#dashRun").onclick = () => startSetup(false);
$("#netRun").onclick = () => startSetup(false);
$("#dashPreview").onclick = () => startSetup(true);
$("#netPreview").onclick = () => startSetup(true);
$("#netCancel").onclick = async () => {
  const applying = S.run.steps[3] === "active";
  const ok = await confirmBox(t("Cancel the run?"), t(applying
    ? "The setup is in the Apply step. Stopping now can leave the PC or the Jetson half set: run the setup again afterwards, over the direct cable."
    : "Nothing has been changed yet in this run."), t("Cancel the run"), t("Keep running"));
  if (ok) post("/api/job/cancel").catch(fail);
};

// ------------------------------------------------------------------ modals
function openModal(html, wide) {
  const m = $("#modal");
  m.className = "card modal" + (wide ? " wide" : "");
  m.innerHTML = html;
  $("#modalBack").classList.add("show");
  const f = m.querySelector("input");
  if (f) setTimeout(() => f.focus(), 50);
}
function closeModal() { $("#modalBack").classList.remove("show"); $("#modal").innerHTML = ""; }
function closePrompt() { if ($("#modal").dataset.prompt) { delete $("#modal").dataset.prompt; closeModal(); } }

function confirmBox(title, text, yes, no) {
  return new Promise(res => {
    openModal(`<div class="mh"><div class="t">${esc(title)}</div></div><p>${esc(text)}</p>
      <div class="mf"><button class="btn ghost" id="mNo">${esc(no)}</button><button class="btn danger" id="mYes">${esc(yes)}</button></div>`);
    $("#mYes").onclick = () => { closeModal(); res(true); };
    $("#mNo").onclick = () => { closeModal(); res(false); };
  });
}
function askPassword(text) {
  return new Promise(res => {
    openModal(`<div class="mh">${ic("i-key", 'width="22" height="22" style="color:var(--gold)"')}<div class="t">${esc(t("Jetson sudo password"))}</div></div>
      <p>${esc(text)}</p><div class="field"><input type="password" id="mPw" autocomplete="off" placeholder="${esc(t("password"))}"></div>
      <div class="faint" style="font-size:12px;margin-top:8px">${esc(t("Kept in memory only while the app is open."))}</div>
      <div class="mf"><button class="btn ghost" id="mNo">${esc(t("Cancel"))}</button><button class="btn gold" id="mYes">${esc(t("Continue"))}</button></div>`);
    const go = () => { const v = $("#mPw").value; if (!v) return; closeModal(); res(v); };
    $("#mYes").onclick = go;
    $("#mPw").onkeydown = e => { if (e.key === "Enter") go(); };
    $("#mNo").onclick = () => { closeModal(); res(null); };
  });
}
function answer(text, remember) {
  delete $("#modal").dataset.prompt;
  closeModal();
  post("/api/job/input", { text, remember: !!remember }).catch(fail);
}
function showPrompt(e) {
  const cancel = `<button class="btn ghost" id="mCancel">${esc(t("Cancel the run"))}</button>`;
  let h = "";
  if (e.kind === "yesno") {
    h = `<div class="mh"><div class="t">${esc(t("A question from the setup"))}</div></div><p>${esc(e.text.replace(/\s*\(Y\/N\)\s*$/, ""))}</p>
      <div class="mf"><button class="btn ghost" data-a="N">${esc(t("No"))}</button><button class="btn gold" data-a="Y">${esc(t("Yes"))}</button></div>`;
  } else if (e.kind === "choice") {
    h = `<div class="mh"><div class="t">${esc(e.text)}</div></div><div class="choice">${(e.options || []).map((o, i) => `<button data-a="${i + 1}">${esc(o)}</button>`).join("")}</div>
      <div class="mf">${cancel}</div>`;
  } else if (e.kind === "cables") {
    h = `<div class="mh">${ic("i-cable", 'width="22" height="22" style="color:var(--gold)"')}<div class="t">${esc(t("Move the cables to the modems"))}</div></div>
      <div class="cables"><svg viewBox="0 0 520 190">
        <use href="#ill-pc" x="10" y="10" width="110" height="92"/><use href="#ill-modem" x="140" y="10" width="110" height="92"/>
        <use href="#ill-modem" x="270" y="10" width="110" height="92"/><use href="#ill-jetson" x="400" y="10" width="110" height="92"/>
        <path class="move" d="M90 110 C 110 150, 170 150, 195 105" fill="none" stroke="currentColor" stroke-width="2"/>
        <path class="move" d="M445 112 C 420 150, 360 150, 330 105" fill="none" stroke="currentColor" stroke-width="2"/>
        <text x="65" y="176">PC "${esc(e.pcAdapter)}" → GDT</text>
        <text x="300" y="176">Jetson ${esc(e.jetsonIface)} → ADT</text></svg></div>
      <p>${esc(t("Both sides are set. Connect the PC to the ground modem and the Jetson to the air modem, then continue to the four link checks."))}</p>
      <div class="mf">${cancel}<button class="btn gold" data-a="">${ic("i-check")}${esc(t("Cables connected"))}</button></div>`;
  } else if (e.kind === "password") {
    h = `<div class="mh">${ic("i-key", 'width="22" height="22" style="color:var(--gold)"')}<div class="t">${esc(t("Jetson sudo password"))}</div></div>
      <div class="field"><input type="password" id="mPw" autocomplete="off"></div>
      <label class="check-line"><input type="checkbox" id="mRemember" checked>${esc(t("Keep it for this session"))}</label>
      <div class="mf">${cancel}<button class="btn gold" id="mPwOk">${esc(t("Continue"))}</button></div>`;
  } else {
    h = `<div class="mh"><div class="t">${esc(t("A question from the setup"))}</div></div><p>${esc(e.text)}</p>
      <div class="field"><input id="mText"></div><div class="mf">${cancel}<button class="btn gold" id="mTextOk">${esc(t("Answer"))}</button></div>`;
  }
  openModal(h, e.kind === "cables");
  $("#modal").dataset.prompt = "1";
  $$("#modal [data-a]").forEach(b => { b.onclick = () => answer(b.dataset.a); });
  const c = $("#mCancel");
  if (c) c.onclick = () => { delete $("#modal").dataset.prompt; closeModal(); post("/api/job/cancel").catch(fail); };
  if ($("#mPwOk")) {
    const go = () => { const v = $("#mPw").value; if (v) answer(v, $("#mRemember").checked); };
    $("#mPwOk").onclick = go;
    $("#mPw").onkeydown = ev => { if (ev.key === "Enter") go(); };
  }
  if ($("#mTextOk")) $("#mTextOk").onclick = () => answer($("#mText").value);
}

// ------------------------------------------------------------------ edit a profile
function openEdit(name) {
  const p = prof(name);
  if (!p) return;
  const routed = (p.pc.routes || []).length > 0;
  const f = (id, label, val, hint = "", full = false) => `<div class="field ${full ? "full" : ""}" data-f="${id}"><label>${esc(t(label))}</label>
    <input id="f_${id}" value="${esc(val)}" spellcheck="false" inputmode="decimal" autocomplete="off">${hint ? `<span class="hint">${esc(t(hint))}</span>` : ""}<span class="err"></span></div>`;
  let h = `<div class="mh">${ic("i-edit", 'width="20" height="20" style="color:var(--gold)"')}<div class="t">${esc(t("Edit {0} values", name.toUpperCase()))}</div>
    <button class="btn ghost x" id="mClose" title="${esc(t("Close"))}">${ic("i-x", 'width="16" height="16"')}</button></div>
    <p>${esc(t(p.description))}</p><div class="form">
    <div class="group">${ic("i-dash")}PC</div>
    ${f("pcIp", "IP address", p.pc.ip)}${f("pcMask", "Mask", p.pc.prefix, "24 or 255.255.255.0")}
    ${routed ? f("pcGw", "Gateway (GDT)", firstVia(p.pc), "the PC's default gateway", true) : ""}
    <div class="group">${ic("i-chip")}Jetson</div>
    ${f("jetsonIp", "IP address", p.jetson.ip)}${f("jetsonMask", "Mask", p.jetson.prefix, "24 or 255.255.255.0")}
    ${routed ? f("jetsonGw", "Gateway (ADT)", firstVia(p.jetson), "the Jetson's route to the PC's subnet") : ""}
    ${routed ? f("radio", "Jetson from the PC", p.adt_radio_ip || "", "the ADT's radio address; empty for none") : ""}
    </div><div class="err" id="fGeneral" style="color:var(--bad);margin-top:12px"></div>
    <div class="mf"><button class="btn ghost" id="mCancelEdit">${esc(t("Cancel"))}</button><button class="btn gold" id="mSave">${esc(t("Save"))}</button></div>`;
  openModal(h, true);
  $("#mClose").onclick = $("#mCancelEdit").onclick = closeModal;
  $("#mSave").onclick = async () => {
    const values = {};
    $$("#modal [data-f]").forEach(el => { values[el.dataset.f] = $("input", el).value.trim(); });
    $$("#modal .field").forEach(el => { el.classList.remove("bad"); $(".err", el).textContent = ""; });
    $("#fGeneral").textContent = "";
    try {
      const r = await fetch("/api/profiles/save", { method: "POST", headers: { "Content-Type": "application/json", "X-TG": "1" }, body: JSON.stringify({ name, values }) });
      const j = await r.json();
      if (j.ok) {
        S.config = j.config;
        S.configKey = "";
        closeModal();
        toast(t("{0} values saved", name.toUpperCase()), "ok");
        renderProfileCards(); renderTopo(); renderRun();
        return;
      }
      for (const [k, v] of Object.entries(j.errors || {})) {
        const el = $(`#modal [data-f="${k}"]`);
        if (el) { el.classList.add("bad"); $(".err", el).textContent = t(v); } else $("#fGeneral").textContent = t(v);
      }
    } catch (e) { fail(e); }
  };
}

// ------------------------------------------------------------------ start server / test page
async function startServer() {
  try {
    const j = await post("/api/start");
    S.start = newStart(j.job.id);
    S.start.steps.find = "active";
    S.job = j.job;
    setPage("test");
    renderSeq();
    renderButtons();
  } catch (e) { fail(e); }
}
$("#dashStart").onclick = startServer;
$("#testStart").onclick = startServer;
$("#dashOpenTest").onclick = () => setPage("test");
$("#testStop").onclick = () => post("/api/server/stop").catch(fail);
$("#testRestart").onclick = () => post("/api/server/restart").catch(fail);
$("#testReload").onclick = () => ensureFrame(true);
// The page in a browser window: opened from here (a press, so the window comes to the front);
// when the window cannot open one, the app opens it in the default browser.
$("#testExternal").onclick = () => {
  const u = currentUrl();
  if (!u) { toast(t("The page address is not known yet."), "bad"); return; }
  const w = window.open(u, "_blank");
  if (w) { try { w.opener = null; } catch { /* other origin */ } toast(t("Opened in the browser"), "ok"); return; }
  post("/api/open", { url: u }).then(() => toast(t("Opened in the browser"), "ok")).catch(fail);
};
function setLogOpen(open) {
  $("#testwrap").classList.toggle("log", open);
  $("#testToggleLog").classList.toggle("on", open);
}
$("#testToggleLog").onclick = () => setLogOpen(!$("#testwrap").classList.contains("log"));
$("#srvClose").onclick = () => setLogOpen(false);
$("#startChip").onclick = e => { e.stopPropagation(); $("#startChipWrap").classList.toggle("open"); };
document.addEventListener("click", e => { if (!e.target.closest("#startChipWrap")) $("#startChipWrap").classList.remove("open"); });

function currentUrl() { return S.testUrl || S.status?.links?.webUrl || ""; }
// The page in the app's look: ?theme=app or app-light, and ?lang=he in Hebrew. The browser button keeps the plain address.
function frameSrc(u) {
  const q = "theme=" + (isLight() ? "app-light" : "app") + (HE_ON ? "&lang=he" : "");
  return u + (u.includes("?") ? "&" : "?") + q;
}
function ensureFrame(force) {
  const u = currentUrl();
  $("#testOver").style.display = u ? "none" : "";
  if (!u) return;
  const src = frameSrc(u);
  if (force || S.frameUrl !== src) { S.frameUrl = src; $("#testFrame").src = src; }
}

const SEQ = [["find", "Find Jetson"], ["update", "Update iperf_web"], ["web", "iperf_web"], ["ip", "Server IP"], ["browser", "Jetson browser"], ["iperf", "iperf3 server"]];
function renderSeq() {
  const st = S.start.steps;
  if (!S.start.jobId && S.iperf.running) st.iperf = "done";
  $("#seq").innerHTML = SEQ.map(([k, label], i) => {
    const s = st[k];
    const inner = s === "done" ? ic("i-check") : s === "fail" ? ic("i-x") : s === "warn" ? "!" : s === "active" ? `<span class="spin" style="width:10px;height:10px"></span>` : i + 1;
    return (i ? `<span class="arrow"></span>` : "") + `<span class="s ${s}"><span class="i">${inner}</span>${esc(t(label))}</span>`;
  }).join("");
  renderStartChip();
}
// One chip for the whole start sequence; a press opens the five steps.
function renderStartChip() {
  const st = S.start.steps, ip = S.iperf;
  const keys = SEQ.map(x => x[0]);
  const name = k => t(SEQ.find(x => x[0] === k)[1]);
  const active = keys.find(k => st[k] === "active");
  const failed = keys.find(k => st[k] === "fail");
  const warned = keys.some(k => st[k] === "warn");
  let cls = "", inner;
  if (S.job && S.job.running && S.job.kind === "start") { cls = "gold"; inner = `<span class="spin"></span>${esc(t("Starting · {0}", active ? name(active) : ""))}`; }
  else if (failed) { cls = "bad"; inner = `<span class="dot"></span>${esc(t("{0} failed", name(failed)))}`; }
  else if (ip.running && warned) { cls = "warn"; inner = `<span class="dot"></span>${esc(t("iperf3 :{0} · with warnings", ip.port))}`; }
  else if (ip.running) { cls = "ok"; inner = `<span class="dot live"></span>${esc(t("Ready · iperf3 :{0}", ip.port))}`; }
  else if (ip.external) { cls = "warn"; inner = `<span class="dot"></span>${esc(t(":{0} used by another program", ip.port))}`; }
  else { inner = `<span class="dot" style="color:var(--faint)"></span>${esc(t("Server not started"))}`; }
  const chip = $("#startChip");
  chip.className = "chip startc " + cls;
  chip.innerHTML = inner + `<span class="arr">▾</span>`;
  chip.title = t("The start steps");
}
function onStartEvent(e, replay) {
  const st = S.start.steps;
  const toast = replay ? () => {} : window.toast;
  const next = k => { if (st[k] === "pending") st[k] = "active"; };
  switch (e.type) {
    case "found": st.find = e.ok ? "done" : "fail"; if (e.ok) next("update"); else { st.update = st.web = st.ip = st.browser = "warn"; } break;
    case "update":
      if (e.state === "checking" || e.state === "updating") st.update = "active";
      else {
        st.update = e.state === "failed" ? "warn" : "done";
        next("web");
        if (e.state === "updated") toast(t("iperf_web on the Jetson was updated to this folder's version."), "ok");
        if (e.state === "failed") toast(t("iperf_web on the Jetson was not updated: {0}. The test runs with its version.", t(e.text || "")), "bad");
      }
      break;
    case "prompt": if (!replay) showPrompt(e); return;
    case "sudo_failed": toast(t("The Jetson did not accept the sudo password."), "bad"); return;
    case "iperf_web": st.web = e.ok ? "done" : "fail"; if (e.ok) next("ip"); break;
    case "server_ip": st.ip = "done"; next("browser"); break;
    case "jetson_browser": st.browser = e.ok ? "done" : "warn"; break;
    case "ssh": ["update", "web", "ip", "browser"].forEach(k => { if (st[k] !== "done") st[k] = "warn"; }); break;
    case "page":
      if (e.ok) { S.testUrl = e.url; if (st.web !== "done") st.web = "done"; if (st.ip !== "done") st.ip = "done"; ensureFrame(true); }
      else if (st.web !== "fail") st.web = "warn";
      break;
    case "log": appendLog($("#srvLog"), { c: e.c === "Gray" ? "DarkGray" : e.c, t: e.t }); return;
    default: return;
  }
  renderSeq();
}
function finishStart(job) {
  if (S.start.jobId !== job.id) return;
  const st = S.start.steps;
  ["find", "update", "web", "ip", "browser"].forEach(k => { if (st[k] === "active" || st[k] === "pending") st[k] = "warn"; });
  st.iperf = S.iperf.running ? "done" : "active";
  S.start.ended = true;
  renderSeq();
}
function onIperf(e) {
  appendLog($("#srvLog"), { c: e.error ? "Red" : "", t: e.t });
  if (e.error) { S.start.steps.iperf = "fail"; renderSeq(); toast(e.t, "bad"); }
}
function onIperfState(e) {
  S.iperf = Object.assign({}, S.iperf, { running: e.running });
  if (e.running) S.start.steps.iperf = "done";
  renderSeq(); renderChips(); renderMini(); renderKpis(); renderButtons();
}

// ------------------------------------------------------------------ jetson page
$("#toolSeg").addEventListener("click", e => {
  const b = e.target.closest("button");
  if (!b) return;
  S.tool = b.dataset.t;
  $$("#toolSeg button").forEach(x => x.classList.toggle("on", x === b));
});
$$("[data-deploy]").forEach(b => b.addEventListener("click", async () => {
  const action = b.dataset.deploy;
  if (action === "restart" && !S.sudo) {
    const pw = await askPassword(t("Restarting iperf_web needs root on the Jetson."));
    if (pw === null) return;
    try { await post("/api/sudo", { password: pw }); S.sudo = true; } catch (e) { fail(e); return; }
  }
  try {
    const j = await post("/api/deploy", { action, tool: S.tool });
    S.job = j.job;
    $("#deployLog").innerHTML = "";
    renderButtons();
  } catch (e) { fail(e); }
}));
$("#sudoSave").onclick = async () => {
  const v = $("#sudoInput").value;
  if (!v) { toast(t("Type the password first."), "bad"); return; }
  try { await post("/api/sudo", { password: v }); $("#sudoInput").value = ""; toast(t("Kept for this session"), "ok"); } catch (e) { fail(e); }
};
$("#sudoForget").onclick = () => post("/api/sudo", { forget: true }).then(() => toast(t("Forgotten"))).catch(fail);
$("#sshSetup").onclick = () => post("/api/setup_ssh").then(() => toast(t("Setup SSH opened in its own window"))).catch(fail);
$$("[data-folder]").forEach(b => { b.onclick = () => post("/api/open_folder", { which: b.dataset.folder }).catch(fail); });

// ------------------------------------------------------------------ history
// Three kinds: network setups (setup_network logs), iperf tests (recorded by the app from the
// Jetson's page) and video sessions (CSV files of the receivers and the sender).
const num = (v, d = 1) => v === null || v === undefined || v === "" ? "–" : (Math.round(Number(v) * 10 ** d) / 10 ** d).toString();
function histLine(l) {
  if (l.kind === "setup") {
    const v = l.verdict || "";
    return { badge: v || "-", cls: v === "PASS" ? "PASS" : v === "FAIL" ? "FAIL" : v ? "DRY" : "INFO",
             label: t("Network") + " · " + ((l.profile || "").toUpperCase() || "—"), detail: "" };
  }
  if (l.kind === "iperf") {
    const parts = [`<b>${esc(l.proto || "")}${l.bw ? " " + esc(l.bw) : ""}</b>`, esc(t(l.dir || ""))];
    parts.push(esc(t("avg {0} Mb/s", num(l.avg, 2))));
    if (l.loss !== null && l.loss !== undefined) parts.push(esc(t("loss {0}%", num(l.loss, 2))));
    if (l.retr !== null && l.retr !== undefined) parts.push(esc(t("retr {0}", l.retr)));
    return { badge: "iperf", cls: "IPERF", label: (l.profile || "").toUpperCase() + (l.status === "interrupted" ? " · " + t("interrupted") : ""), detail: parts.map(x => `<bdi>${x}</bdi>`).join(" · ") };
  }
  const side = { pc_rx: "PC receives", jetson_rx: "Jetson receives", jetson_tx: "Jetson sends" }[l.side] || l.side;
  const parts = [`<b>${esc(t(side))}</b>`, esc(num(l.avg, 2) + " Mb/s")];
  if (l.lost !== null && l.lost !== undefined) parts.push(esc(t("lost {0}", num(l.lost, 0))));
  parts.push(esc(t("{0} s", l.seconds)));
  return { badge: t("video"), cls: "VIDEO", label: l.done ? "" : t("not finished"), detail: parts.map(x => `<bdi>${x}</bdi>`).join(" · ") };
}
function renderHistory() {
  const f = S.histFilter || "all";
  const items = (S.hist || []).filter(l => f === "all" || l.kind === f);
  $$("#histFilter button").forEach(b => b.classList.toggle("on", b.dataset.f === f));
  $("#histList").innerHTML = items.length ? items.map(l => {
    const h = histLine(l);
    return `<button class="item ${S.histSel === l.name ? "sel" : ""}" data-n="${esc(l.name)}"><span class="t">${esc(l.time)}</span>
      <span><span class="badge ${h.cls}">${esc(h.badge)}</span></span>${h.detail ? `<span class="d">${h.detail}</span>` : ""}
      <span class="p">${esc(h.label)}</span></button>`;
  }).join("") : `<div class="faint" style="padding:10px">${esc(t("No runs yet."))}</div>`;
  if (S.jetsonNote && (f === "all" || f === "video"))
    $("#histList").insertAdjacentHTML("beforeend", `<div class="faint" style="padding:10px;font-size:12px">${esc(t("The Jetson's video sessions are missing"))}: ${esc(t(S.jetsonNote))}</div>`);
}
async function loadHistory() {
  try {
    const h = await getJson("/api/history");
    S.hist = h.items || [];
    S.jetsonNote = h.jetsonNote || "";
    renderHistory();
    if (!S.histSel && S.hist.length) openLog(S.hist[0].name);
  } catch (e) { fail(e); }
}
async function openLog(name) {
  S.histSel = name;
  $$("#histList .item").forEach(b => b.classList.toggle("sel", b.dataset.n === name));
  $("#histTitle").textContent = name;
  $("#histTxt").disabled = false;
  try {
    const r = await fetch("/api/log?name=" + encodeURIComponent(name));
    const text = await r.text();
    const el = $("#histLog");
    el.innerHTML = "";
    text.split(/\r?\n/).forEach(x => {
      const c = /\bPASS\b|: OK|OK$/.test(x) ? "Green" : /\bFAIL\b|ERROR|Failed/.test(x) ? "Red" : /\bWARN\b|Warning|leftover/.test(x) ? "Yellow" : /^\S+ \[\d\/5\]/.test(x) ? "Cyan" : "";
      appendLog(el, { c, t: x });
    });
    el.scrollTop = 0;
  } catch (e) { fail(e); }
}
$("#histList").addEventListener("click", e => { const b = e.target.closest(".item"); if (b) openLog(b.dataset.n); });
$("#histRefresh").onclick = loadHistory;
$("#histFilter").addEventListener("click", e => { const b = e.target.closest("button"); if (b) { S.histFilter = b.dataset.f; renderHistory(); } });

// The workbook's sheet names, headers and words, in the app's language.
const XLSX_WORDS = ["Summary", "Time", "Kind", "Profile", "Result", "Details", "File", "Network setups", "PC adapter", "PC addresses",
  "Jetson addresses", "Checks", "Setup time", "Check", "Detail", "iperf tests", "Start", "End", "Protocol", "Direction", "Bitrate (-b)",
  "Duration (-t)", "Streams (-P)", "Average Mb/s", "Min Mb/s", "Max Mb/s", "Loss %", "Lost", "Total", "Jitter ms", "Retransmits",
  "Intervals", "Status", "Final", "Command", "iperf intervals", "Test start", "Start s", "End s", "Mb/s", "Video sessions", "Side",
  "Seconds", "Average fps", "Lost %", "Out of order", "Keyframes", "Frames", "Average CPU %", "Max temperature °C", "Finished",
  "Video seconds", "Session start", "In Mb/s", "Out Mb/s", "Packets/s", "fps", "Decoder drops", "NIC FIFO drops", "Socket drops",
  "UDP buffer errors", "Ethernet in Mb/s", "Ethernet out Mb/s", "Send drops", "File loops", "CPU %", "Temperature °C", "Video window",
  "Network setup", "iperf test", "Video session", "Jetson = server", "PC to Jetson", "Jetson to PC", "average", "loss", "done",
  "interrupted", "not finished", "lost", "PC receives", "Jetson receives", "Jetson sends", "yes", "no", "Note",
  "The Jetson's video sessions are missing", "Frames shown", "Network delay ms", "End-to-end delay ms", "Max end-to-end delay ms",
  "Freezes", "Freeze ms", "Decode errors", "Average jitter ms", "Average end-to-end delay ms", "Video file", "Sent as", "Damaged packets", "Other stream packets"];

// Save As opens on the PC (in front of this window); then the file can be opened from the toast.
async function exportHistory(body, btn) {
  const label = btn.innerHTML;
  btn.disabled = true;
  btn.innerHTML = `<span class="spin"></span>${esc(t("Saving…"))}`;
  try {
    const r = await post("/api/export", body);
    if (r.cancelled) return;
    toast(t("Saved: {0}", r.path), "ok", [
      [t("Open"), () => post("/api/open_path", { path: r.path }).catch(fail)],
      [t("Open folder"), () => post("/api/open_path", { path: r.path, folder: true }).catch(fail)],
    ]);
  } catch (e) { fail(e); } finally { btn.disabled = false; btn.innerHTML = label; }
}
$("#histTxt").onclick = () => { if (S.histSel) exportHistory({ kind: "txt", name: S.histSel }, $("#histTxt")); };
$("#histXlsx").onclick = () => {
  const labels = {};
  XLSX_WORDS.forEach(w => { labels[w] = t(w); });
  exportHistory({ kind: "xlsx", lang: HE_ON ? "he" : "en", labels }, $("#histXlsx"));
};

// ------------------------------------------------------------------ video page
// The Jetson sends a file of the videos folder to this PC. Left: the file itself, played here.
// Right: what arrived (the app decodes it and hands the pictures over as MJPEG). Below: the last second, and 120 s of history.
const V = {
  files: [], ffmpeg: true, loaded: false,
  state: { phase: "idle" }, rows: [], warn: null,
  last: null, lastAt: 0,                    // the newest second, and when it came (for the position between two seconds)
  // The defaults: what passed the RF link cleanly (re-encoded H.265 1.5M, 1140-byte packets, paced 1.5x).
  form: Object.assign({ file: "", mode: "encode", codec: "h265", bitrate: "1.5M", size: "source", rate: 0, gop: "1", dscp: "", pkt: 6, pace: 1.5, port: "5004", jitter: "100", once: false },
                      (() => { try { return JSON.parse(stored("tg.video") || "{}"); } catch { return {}; } })()),
};
const vBusy = () => ["starting", "running", "stopping"].includes(V.state.phase);
const vFileInfo = name => V.files.find(f => f.name === name);
const fmtClock = s => !(s >= 0) ? "–:––" : Math.floor(s / 60) + ":" + String(Math.floor(s % 60)).padStart(2, "0") + "." + Math.floor(s * 10 % 10);

function vHeights() {
  // The sizes offered: the file's own, and the usual heights below it (never larger than the file).
  const f = vFileInfo(V.form.file), h = f?.height || 0;
  return [1080, 720, 480, 360, 240].filter(x => !h || x < h);
}
function renderVideoForm() {
  const f = V.form;
  const sel = $("#vFile");
  sel.innerHTML = V.files.length
    ? V.files.map(x => `<option value="${esc(x.name)}">${esc(x.name)}</option>`).join("")
    : `<option value="">${esc(t("No video files in the folder"))}</option>`;
  if (!vFileInfo(f.file)) f.file = V.files[0]?.name || "";
  sel.value = f.file;
  const fi = vFileInfo(f.file);
  const bits = [];
  if (fi) {
    if (fi.width) bits.push(`${fi.width}x${fi.height}`);
    if (fi.codec) bits.push(String(fi.codec).toUpperCase().replace("H264", "H.264").replace("HEVC", "H.265"));
    if (fi.fps) bits.push(num(fi.fps, 2) + " fps");
    if (fi.bitrate) bits.push(fi.bitrate >= 1e6 ? num(fi.bitrate / 1e6, 2) + " Mb/s" : Math.round(fi.bitrate / 1e3) + " kb/s");
    if (fi.duration) bits.push(num(fi.duration, 1) + " s");
    bits.push(fi.size >= 1048576 ? num(fi.size / 1048576, 1) + " MB" : Math.round(fi.size / 1024) + " KB");
  }
  $("#vInfo").innerHTML = bits.map(b => `<span>${esc(b)}</span>`).join("");

  $$("#vMode button").forEach(b => b.classList.toggle("on", b.dataset.v === f.mode));
  $$("#vOnce button").forEach(b => b.classList.toggle("on", (b.dataset.v === "once") === !!f.once));
  $("#page-video .vsetup").classList.toggle("copy", f.mode !== "encode");
  $("#vCodec").value = f.codec;
  const heights = vHeights();
  if (f.size !== "source" && !heights.includes(parseInt(f.size, 10))) f.size = "source";
  $("#vSize").innerHTML = `<option value="source">${esc(t("As in the file"))}${fi?.height ? " · " + fi.height + "p" : ""}</option>` +
    heights.map(h => `<option value="${h}p">${h}p</option>`).join("");
  $("#vSize").value = f.size;
  const rates = [60, 50, 30, 25, 24, 15, 10, 5].filter(r => !fi?.fps || r < fi.fps + 0.5);
  if (f.rate && !rates.includes(Number(f.rate))) f.rate = 0;
  $("#vRate").innerHTML = `<option value="0">${esc(t("As in the file"))}${fi?.fps ? " · " + num(fi.fps, 2) : ""}</option>` + rates.map(r => `<option value="${r}">${r}</option>`).join("");
  $("#vRate").value = String(f.rate || 0);
  // packet size: N MPEG-TS packets of 188 bytes after the 12-byte RTP header
  $("#vPkt").innerHTML = [7, 6, 5, 4, 3, 2, 1].map(k => `<option value="${k}">${esc(t("{0} bytes", 12 + 188 * k))}${k === 6 ? " · " + esc(t("default")) : ""}</option>`).join("");
  $("#vPkt").value = String(f.pkt || 6);
  // pacing: the sender sends at most this many times the video's rate, evenly (0 = off: a burst per frame)
  $("#vPace").innerHTML = [0, 1.25, 1.5, 2, 3].map(x => `<option value="${x}">${esc(x ? x + "×" : t("Off"))}${x === 1.5 ? " · " + esc(t("default")) : ""}</option>`).join("");
  $("#vPace").value = String(f.pace ?? 1.5);
  [["vBitrate", "bitrate"], ["vGop", "gop"], ["vDscp", "dscp"], ["vPort", "port"], ["vJitter", "jitter"]].forEach(([id, k]) => { if (document.activeElement !== $("#" + id)) $("#" + id).value = f[k]; });
  renderVideoOriginal();
}
function readVideoForm() {
  const f = V.form;
  f.file = $("#vFile").value; f.codec = $("#vCodec").value; f.size = $("#vSize").value; f.rate = Number($("#vRate").value) || 0;
  f.pkt = Number($("#vPkt").value) || 6;
  f.pace = Number($("#vPace").value) || 0;
  f.bitrate = $("#vBitrate").value.trim(); f.gop = $("#vGop").value.trim(); f.dscp = $("#vDscp").value.trim();
  f.port = $("#vPort").value.trim(); f.jitter = $("#vJitter").value.trim();
  store("tg.video", JSON.stringify(f));
}
// What is wrong with the form: [field id, text] pairs. Checked here as the server checks it.
function checkVideoForm() {
  const f = V.form, bad = [];
  const n = (s, lo, hi, int) => { const v = Number(s); return s !== "" && isFinite(v) && v >= lo && v <= hi && (!int || Number.isInteger(v)); };
  if (!vFileInfo(f.file)) bad.push(["vFile", t("Choose a video file from the folder.")]);
  if (f.mode === "encode") {
    const m = /^(\d+(?:\.\d+)?)([kKmM]?)$/.exec(f.bitrate);
    const bps = m ? Number(m[1]) * ({ k: 1e3, m: 1e6 }[m[2].toLowerCase()] || 1) : 0;
    if (!(bps >= 50e3 && bps <= 100e6)) bad.push(["vBitrate", t("50k to 100M, for example 2M")]);
    if (!n(f.gop, 0.1, 30)) bad.push(["vGop", t("0.1 to 30 seconds")]);
  }
  if (f.dscp !== "" && !n(f.dscp, 0, 63, true)) bad.push(["vDscp", t("0 to 63, or empty")]);
  if (!n(f.port, 1024, 65535, true)) bad.push(["vPort", t("1024 to 65535")]);
  if (!n(f.jitter, 0, 3000, true)) bad.push(["vJitter", t("0 to 3000 ms")]);
  return bad;
}
function showVideoFormErrors(bad) {
  $$("#page-video .field").forEach(el => { el.classList.remove("bad"); const e = $(".err", el); if (e) e.remove(); });
  bad.forEach(([id, text]) => {
    const fld = $("#" + id).closest(".field");
    fld.classList.add("bad");
    fld.insertAdjacentHTML("beforeend", `<div class="err">${esc(text)}</div>`);
  });
  if (bad.some(([id]) => ["vGop", "vDscp", "vPort", "vJitter"].includes(id))) $("#vAdv").open = true;
}

async function loadVideoFiles(quiet) {
  try {
    const r = await getJson("/api/video/files");
    V.files = r.files || [];
    V.ffmpeg = !!r.ffmpeg;
    V.dir = r.dir || "";
    V.loaded = true;
    renderVideoForm();
    renderVideoState();
  } catch (e) { if (!quiet) fail(e); }
}

// ---- the two pictures
function renderVideoOriginal() {
  // While the Jetson re-encodes: its own copy of one pass (what went into the link), else the file.
  const p = V.state.params || {}, busy = vBusy(), sent = busy && p.original === "sent" && p.sentCopy ? p.sentCopy : "";
  const v = $("#vOrig"), file = busy ? (p.file || V.form.file) : V.form.file, name = sent ? "sent:" + sent : file;
  const src = sent ? "/api/video/source?sent=" + encodeURIComponent(sent) : file ? "/api/video/source?name=" + encodeURIComponent(file) : "";
  $("#vOrigNote").textContent = sent ? t("As the Jetson's encoder sent it, before the link")
    : busy && p.originalNote ? t("The file, played on this PC") + " · " + t("no copy as sent") : t("The file, played on this PC");
  $("#vOrigNote").title = busy && !sent && p.originalNote ? t(p.originalNote) : "";
  if (v.dataset.name !== name) {
    v.dataset.name = name;
    delete v.dataset.bad;
    if (src) v.src = src; else v.removeAttribute("src");
    v.load();
  }
  $("#vOrigEmpty").textContent = !name ? t("Put a video file in the folder, then read it again.")
    : v.dataset.bad ? t("This window cannot play this kind of file. The received picture is still shown.") : "";
}
$("#vOrig").addEventListener("error", () => { $("#vOrig").dataset.bad = "1"; renderVideoOriginal(); });

// Keeps the original at the place of the file that should be on the screen now: the sender's
// timeline, later by the usual delay. Off by more than 150 ms: it jumps there. Less: it plays a little faster or slower.
function syncVideoOriginal() {
  const v = $("#vOrig"), st = V.state, r = V.last;
  const playing = st.phase === "running" && st.steps?.picture === "done";
  if (!playing || v.dataset.bad || !v.dataset.name) { if (!v.paused) v.pause(); return; }
  if (v.paused) v.play().catch(() => {});
  if (!r || r.pos === null || r.pos === undefined || !(v.duration > 0)) return;
  const len = r.loop_len > 1 ? Math.min(r.loop_len, v.duration) : v.duration;
  let want = r.pos + (performance.now() - V.lastAt) / 1000;
  if (!st.params?.once) want %= len;
  want = Math.min(want, v.duration - 0.05);
  let off = v.currentTime - want;
  if (!st.params?.once && v.currentTime <= len + 0.2) { if (off > len / 2) off -= len; else if (off < -len / 2) off += len; }
  if (Math.abs(off) > 0.15) { v.currentTime = want; v.playbackRate = 1; }
  else v.playbackRate = Math.abs(off) > 0.04 ? (off < 0 ? 1.06 : 0.94) : 1;      // a small lead or lag: closed gently, without a jump
}
function renderVideoPanes() {
  const st = V.state, img = $("#vRecv"), busy = vBusy();
  const want = busy && st.steps?.receiver === "done" ? "/api/video/stream?id=" + st.id : "";
  if (want && img.dataset.stream !== String(st.id)) { img.dataset.stream = String(st.id); img.src = want; }
  if (!busy && st.phase !== "ended" && img.dataset.stream) { delete img.dataset.stream; img.removeAttribute("src"); }
  const shown = st.steps?.picture === "done";
  $("#vRecvEmpty").textContent = st.steps?.picture === "fail" ? t("The decoder stopped. The counters continue without a picture.")
    : busy && !shown ? t("Waiting for the first picture…")
    : !busy && !img.dataset.stream ? t("The received video appears here after Send.") : "";
  const r = V.last, frozen = busy && shown && !!r?.frozen;
  $("#vRecv").closest(".vbox").classList.toggle("frozen", frozen);
  $("#vBadge").innerHTML = frozen ? `<span class="chip bad">${esc(t("frozen"))}</span>`
    : st.phase === "ended" && img.dataset.stream ? `<span class="chip">${esc(t("ended"))}</span>`
    : busy && shown ? `<span class="chip ok"><span class="dot ok"></span>${esc(t("live"))}</span>` : "";
  const v = $("#vOrig");
  $("#vPosA").textContent = v.duration > 0 ? fmtClock(v.currentTime) + " / " + fmtClock(v.duration) : "";
  syncVideoOriginal();
}
setInterval(() => { if (S.page === "video" && vBusy()) { const v = $("#vOrig"); if (v.duration > 0) $("#vPosA").textContent = fmtClock(v.currentTime) + " / " + fmtClock(v.duration); } }, 200);

// ---- state: buttons, steps, messages
function renderVideoState() {
  const st = V.state, busy = vBusy();
  $("#page-video .vsetup").classList.toggle("busy", busy);
  $("#vSend").style.display = busy ? "none" : "";
  $("#vStop").style.display = busy ? "" : "none";
  $("#vStop").disabled = st.phase === "stopping";
  $("#vSend").disabled = !V.files.length || !V.ffmpeg || lcBusy();
  $("#vCheckBtn").style.display = busy ? "none" : "";
  $("#vCheckBtn").disabled = lcBusy();
  const steps = [["file", t("File on the Jetson")], ["receiver", t("Receiver")], ["sender", t("Sender")], ["picture", t("Picture")]];
  $("#vSeq").innerHTML = st.steps ? steps.map(([k, label], i) => {
    const s = st.steps[k] || "pending";
    const mark = s === "done" ? ic("i-check") : s === "fail" ? ic("i-x") : s === "active" ? `<span class="spin"></span>` : String(i + 1);
    return (i ? `<span class="arrow"></span>` : "") + `<span class="s ${s === "skip" ? "" : s}"><span class="i">${mark}</span>${esc(label)}</span>`;
  }).join("") : "";
  const p = st.params || {};
  const sent = !st.steps ? "" : p.mode === "encode"
    ? [String(p.codec || "").toUpperCase().replace("H26", "H.26"), p.bitrate, p.scale || t("size as in the file"), p.rate ? p.rate + " fps" : ""].filter(Boolean).join(" · ")
    : t("as is");
  const sentAll = sent + (p.packetBytes && p.packetBytes !== 1328 ? " · " + t("{0} bytes", p.packetBytes) : "")
    + (p.paceKbps ? " · " + t("paced {0} kbit/s", p.paceKbps) : "");
  $("#vChip").innerHTML = st.phase === "running" ? `<span class="chip gold"><span class="spin"></span><span class="ltr">${esc(p.file || "")}</span> · <bdi>${esc(sentAll)}</bdi>${p.pcIp ? ` → <span class="ltr">${esc(p.pcIp)}:${esc(p.port)}</span>` : ""}</span>`
    : st.phase === "starting" ? `<span class="chip gold"><span class="spin"></span>${esc(t("Starting…"))}</span>`
    : st.phase === "stopping" ? `<span class="chip"><span class="spin"></span>${esc(t("Stopping…"))}</span>`
    : st.phase === "ended" ? `<span class="chip ${st.error ? "bad" : "ok"}">${esc(st.error ? t("Stopped with an error") : t("Finished"))}${st.csv ? ` · <span class="ltr">${esc(st.csv)}</span>` : ""}</span>` : "";
  const msg = $("#vMsg");
  const text = st.error || (busy ? V.warn || st.warn : "") || (!V.ffmpeg && V.loaded ? "ffmpeg was not found on this PC. Copy the tools\\ffmpeg folder from a PC that has it, or (with internet): winget install --id Gyan.FFmpeg -e" : "");
  msg.className = "vmsg " + (st.error || !V.ffmpeg ? "bad" : "warn");
  msg.textContent = text ? t(text) : "";
  renderVideoPanes();
}

// ---- the numbers
function vTile(k, v, unit, sub, cls) {
  return `<div class="vt ${cls || ""}"><div class="k">${esc(k)}</div><div class="v">${esc(v)}${unit ? `<small>${esc(unit)}</small>` : ""}</div><div class="s">${sub || "&nbsp;"}</div></div>`;
}
function renderVideoTiles() {
  const r = V.last, tx = r?.tx || {}, idle = r ? "" : "idle";
  const n = (v, d = 0) => v === null || v === undefined ? "–" : num(v, d);
  const ms = v => v === null || v === undefined ? "–" : v >= 100 ? String(Math.round(v)) : num(v, 1);
  const html = [
    vTile(t("Bitrate in"), r ? fmtRate(r.in_mbps) : "–", "Mb/s", r ? esc(t("{0} packets/s", n(r.pkt_s))) : "", idle),
    vTile(t("Frames per second"), r ? n(r.shown_fps) : "–", "fps", r ? esc(t("{0} arrived · {1} keyframes", n(r.fps), n(r.keyframes))) : "", idle || (r.picture && r.input && r.shown_fps === 0 ? "bad" : "")),
    vTile(t("Lost packets"), r ? n(r.lost_total) : "–", r ? num(r.lost_pct, 2) + "%" : "",
      r ? esc([t("{0} this second", n(r.lost)), t("{0} out of order", n(r.reorder_total)), r.late_total ? t("{0} too late", n(r.late_total)) : "", r.dup_total ? t("{0} twice", n(r.dup_total)) : "", r.other_total ? t("{0} of another stream, left out", n(r.other_total)) : ""].filter(Boolean).join(" · ")) : "",
      idle || (r.lost > 0 ? "bad" : r.lost_total > 0 || r.late_total > 0 ? "warn" : "")),
    // Arrived, but not whole: cut short, or MPEG-TS packets missing or changed inside. The RTP numbers cannot show it.
    vTile(t("Damaged packets"), r ? n(r.damaged_total) : "–", "", r ? esc(t("{0} this second · {1} decode errors", n(r.damaged), n(r.dec_err_total))) : "",
      idle || (r.damaged > 0 ? "bad" : r.damaged_total > 0 || r.dec_err_total > 0 ? "warn" : "")),
    vTile(t("Jitter"), r ? ms(r.jitter_ms) : "–", "ms", r ? esc(t("between frames, on arrival")) : "", idle),
    vTile(t("End-to-end delay"), r ? ms(r.delay_ms) : "–", "ms", r ? esc(t("max {0} · network {1} ms", ms(r.delay_max_ms), ms(r.net_ms === null || r.net_ms === undefined ? null : Math.max(0, r.net_ms)))) : "", idle),
    vTile(t("Picture freezes"), r ? n(r.freezes_total) : "–", "", r ? esc(t("{0} s frozen in all", num((r.freeze_ms_total || 0) / 1000, 1))) : "", idle || (r.frozen ? "bad" : r.freezes_total > 0 ? "warn" : "")),
    vTile(t("Jetson sends"), tx.out_mbps === undefined || tx.out_mbps === null ? "–" : fmtRate(tx.out_mbps), "Mb/s",
      r && r.tx ? esc([tx.cpu_pct !== null && tx.cpu_pct !== undefined ? "CPU " + n(tx.cpu_pct) + "%" : "", tx.temp_c !== null && tx.temp_c !== undefined ? n(tx.temp_c) + "°C" : "",
        t("pass {0}", (tx.loops || 0) + 1), tx.tx_drop ? t("{0} send drops", tx.tx_drop) : "",
        tx.pace_ms !== null && tx.pace_ms !== undefined ? t("paced, up to {0} ms waiting", n(tx.pace_ms)) : "", tx.pace_drop ? t("{0} dropped by the pacing", tx.pace_drop) : ""].filter(Boolean).join(" · ")) : "",
      idle || (tx.tx_drop > 0 || tx.pace_drop > 0 ? "warn" : "")),
  ];
  $("#vTiles").innerHTML = html.join("");
}
// One chart: 120 s wide, the newest second at the right edge. series: [values, line class, area class].
function vChart(id, series, unit, floor) {
  const W = 600, H = 76, n = 120;
  const all = series.flatMap(s => s[0]).filter(v => v !== null && v !== undefined);
  const max = niceMax(Math.max(floor, ...all) * 1.1);
  const len = series[0][0].length;
  const X = i => W - (len - 1 - i) * (W / (n - 1));
  const Y = v => H - 3 - Math.min(1, v / max) * (H - 8);
  let s = `<path class="gl" d="M0 ${Y(max / 2)} H${W}"/><path class="gl" d="M0 ${Y(0)} H${W}"/>`;
  series.forEach(([vals, line, area]) => {
    // a second without a value breaks the line
    let d = "", pen = false, firstX = null, lastX = null;
    vals.forEach((v, i) => {
      if (v === null || v === undefined) { pen = false; return; }
      d += (pen ? " L" : " M") + X(i).toFixed(1) + " " + Y(v).toFixed(1);
      pen = true;
      if (firstX === null) firstX = X(i);
      lastX = X(i);
    });
    if (!d) return;
    if (area && vals.every(v => v !== null && v !== undefined) && vals.length > 1)
      s += `<path class="${area}" d="M${firstX.toFixed(1)} ${Y(0)} L${d.trim().slice(1).replace(/ M/g, " L")} L${lastX.toFixed(1)} ${Y(0)} Z"/>`;
    s += `<path class="${line}" d="${d.trim()}"/>`;
  });
  $("#" + id).innerHTML = s;
  $("#" + id + "Max").textContent = t("scale {0}", max + " " + unit);
}
function renderVideoCharts() {
  const rows = V.rows, col = k => rows.map(r => r[k]);
  vChart("vcRate", [[col("in_mbps"), "rxl", "rxa"], [rows.map(r => r.tx ? r.tx.out_mbps : null), "txl"]], "Mb/s", 0.5);
  vChart("vcLoss", [[col("reorder"), "txl"], [col("damaged"), "warnl"], [col("lost"), "badl", "bada"]], t("packets"), 4);
  vChart("vcDelay", [[col("delay_ms"), "rxl"], [col("delay_max_ms"), "txl"]], "ms", 50);
  vChart("vcJitter", [[col("jitter_ms"), "rxl"]], "ms", 2);
}
function renderVideoLive() { renderVideoTiles(); renderVideoCharts(); renderVideoPanes(); }

function setVideoState(st, full) {
  const newId = st.id !== V.state.id;
  if (full) {
    V.rows = (st.rows || []).slice(-120);
    V.last = V.rows[V.rows.length - 1] || null;
    V.lastAt = performance.now();
    $("#vLog").innerHTML = "";
    (st.lines || []).forEach(l => appendLog($("#vLog"), l));
  } else if (newId) { V.rows = []; V.last = null; $("#vLog").innerHTML = ""; }
  if (newId) V.warn = null;
  const was = V.state.phase;
  V.state = st;
  if (st.phase === "ended" && was !== "ended" && !full) {
    if (st.error) toast(t(st.error), "bad");
    V.last = V.last ? Object.assign({}, V.last, { frozen: false }) : null;
  }
  renderVideoOriginal();
  renderVideoState();
  renderVideoLive();
}
function onVideo(d) {
  if (d.ev === "state") setVideoState(d.state, false);
  else if (d.ev === "sec") {
    if (d.id !== V.state.id) return;
    V.rows.push(d.s);
    while (V.rows.length > 120) V.rows.shift();
    V.last = d.s;
    V.lastAt = performance.now();
    if (V.warn !== d.warn) { V.warn = d.warn; renderVideoState(); }
    if (S.page === "video") renderVideoLive();
  } else if (d.ev === "log") appendLog($("#vLog"), d);
}

async function sendVideo() {
  readVideoForm();
  const bad = checkVideoForm();
  showVideoFormErrors(bad);
  if (bad.length) return;
  const f = V.form;
  $("#vSend").disabled = true;
  try {
    const body = { file: f.file, mode: f.mode, codec: f.codec, bitrate: f.bitrate, size: f.size, rate: f.rate, gop: f.gop, port: Number(f.port), jitter: Number(f.jitter), once: !!f.once, dscp: f.dscp === "" ? -1 : Number(f.dscp), tsPerPacket: Number(f.pkt) || 6, pace: Number(f.pace) || 0 };
    setVideoState(await post("/api/video/start", body), true);
  } catch (e) { fail(e); renderVideoState(); }
}
$("#vSend").onclick = sendVideo;
$("#vStop").onclick = () => { $("#vStop").disabled = true; post("/api/video/stop").catch(fail); };

// ---- link check: the Jetson sends numbered packets with known contents, each compared here byte by byte
const LC = { state: { phase: "idle" }, timer: null };
const lcBusy = () => ["starting", "running"].includes(LC.state.phase);
function setLinkCheck(st) {
  const was = LC.state.phase;
  LC.state = st;
  if (st.phase === "ended" && was !== "ended" && was !== "idle" && st.error && st.error !== "Stopped.") toast(t(st.error), "bad");
  renderLinkCheck();
  renderVideoState();
}
function lcVerdict(st) {
  // [class, text] lines: what the numbers mean
  const T = st.totals || {}, rows = st.rows || [], out = [];
  if (st.error) out.push(["bad", t(st.error)]);
  if (!rows.length) return out;
  if (T.changed > 0) out.push(["bad", t("The link changed the contents of {0} packets that still arrived ({1} bytes in all). A video stream counts them as received, and its picture breaks.", T.changed, T.changed_bytes)]);
  if (T.cut > 0) out.push(["bad", t("{0} packets arrived shorter than they were sent.", T.cut)]);
  // a size from which (almost) nothing passes, while the smaller ones do: the link's MTU
  let mtu = null;
  rows.forEach((r, i) => { if (mtu === null && i > 0 && r.lost_pct >= 90 && rows.slice(0, i).every(x => x.lost_pct < 50)) mtu = r.size; });
  if (mtu !== null) out.push(["bad", t("Packets of {0} bytes and larger do not pass: the link carries smaller packets only.", mtu)]);
  const under = rows.filter(r => mtu === null || r.size < mtu), sent = under.reduce((a, r) => a + r.sent, 0), lost = under.reduce((a, r) => a + r.lost, 0);
  if (lost > 0) out.push([lost / sent >= 0.02 ? "bad" : "warn", t("{0}% of the packets were lost on the way ({1} of {2}).", num(100 * lost / sent, 2), lost, sent)]);
  if (T.duplicates > 0) out.push(["warn", t("{0} packets arrived twice.", T.duplicates)]);
  if (T.reordered > 0) out.push(["warn", t("{0} packets arrived out of order.", T.reordered)]);
  if (T.unrecognized > 0) out.push(["warn", t("{0} packets arrived that were not the check's (changed beyond recognition, or other traffic on the port).", T.unrecognized)]);
  if (!out.length && st.phase === "ended") out.push(["ok", t("Every packet arrived whole and unchanged, at every size.")]);
  return out;
}
function renderLinkCheck() {
  const st = LC.state, card = $("#vCheck");
  card.style.display = st.phase === "idle" ? "none" : "";
  if (st.phase === "idle") return;
  const busy = lcBusy();
  $("#vCheckHead").innerHTML = st.host ? `<span>${esc(t("Jetson → {0}", ""))}</span><span class="ltr">${esc(st.host)}:${esc(st.port)}</span>${st.profile ? " · " + esc(st.profile.toUpperCase()) : ""}` : "";
  const expected = (st.sizes || []).length * (st.count || 0);
  const pct = expected ? Math.min(100, 100 * (st.received || 0) / expected) : 0;
  $("#vCheckRun").innerHTML = busy
    ? `<div class="row"><span class="spin"></span><span>${esc(st.phase === "starting" ? t("Starting…") : t("{0} of {1} packets arrived", st.received || 0, expected))}</span>
         <span class="faint">${esc(t("about {0} s", st.seconds))}</span><button class="btn danger sm push" id="vCheckStop"><svg><use href="#i-stop"/></svg>${esc(t("Stop"))}</button></div>
       <div class="bar"><i style="width:${pct.toFixed(1)}%"></i></div>`
    : `<div class="faint">${esc(t("{0} packets of each size, {1} per second.", st.count, st.rate))} ${esc(hhmm(st.started))}</div>`;
  const stopBtn = $("#vCheckStop");
  if (stopBtn) stopBtn.onclick = () => post("/api/linkcheck/stop").catch(fail);
  const rows = st.rows || [];
  const cell = (v, cls) => `<td class="${v > 0 ? cls : "zero"}">${esc(v)}</td>`;
  $("#vCheckTable").innerHTML = rows.length ? `<table class="vtable"><thead><tr><th>${esc(t("Size (bytes)"))}</th><th>${esc(t("Sent"))}</th><th>${esc(t("Whole"))}</th>
      <th>${esc(t("Changed"))}</th><th>${esc(t("Cut short"))}</th><th>${esc(t("Lost"))}</th><th>${esc(t("Lost %"))}</th></tr></thead><tbody>` +
    rows.map(r => `<tr><td>${esc(r.size)}</td><td>${esc(r.sent)}</td><td class="${r.whole === r.sent ? "good" : ""}">${esc(r.whole)}</td>${cell(r.changed, "bad")}${cell(r.cut, "bad")}${cell(r.lost, r.lost_pct >= 2 ? "bad" : "warn")}
      <td class="${r.lost_pct >= 2 ? "bad" : r.lost_pct > 0 ? "warn" : "zero"}">${esc(num(r.lost_pct, 2))}</td></tr>`).join("") + `</tbody></table>` : "";
  $("#vCheckVerdict").innerHTML = lcVerdict(st).map(([c, text]) => `<li class="${c}">${esc(text)}</li>`).join("");
}
$("#vCheckBtn").onclick = async () => {
  readVideoForm();
  const port = Number(V.form.port);
  if (!(port >= 1024 && port <= 65535)) { showVideoFormErrors([["vPort", t("1024 to 65535")]]); return; }
  $("#vCheckBtn").disabled = true;
  try { setLinkCheck(await post("/api/linkcheck/start", { port })); }
  catch (e) { fail(e); renderVideoState(); }
};
$("#vRefresh").onclick = () => loadVideoFiles();
$("#vFolder").onclick = () => post("/api/open_folder", { which: "videos" }).catch(fail);
$("#vMode").addEventListener("click", e => { const b = e.target.closest("button"); if (b) { readVideoForm(); V.form.mode = b.dataset.v; readVideoFormSave(); } });
$("#vOnce").addEventListener("click", e => { const b = e.target.closest("button"); if (b) { readVideoForm(); V.form.once = b.dataset.v === "once"; readVideoFormSave(); } });
function readVideoFormSave() { store("tg.video", JSON.stringify(V.form)); showVideoFormErrors([]); renderVideoForm(); }
["vFile", "vCodec", "vSize", "vRate", "vPkt", "vPace"].forEach(id => $("#" + id).addEventListener("change", () => { readVideoForm(); renderVideoForm(); }));
["vBitrate", "vGop", "vDscp", "vPort", "vJitter"].forEach(id => $("#" + id).addEventListener("change", () => { readVideoForm(); showVideoFormErrors(checkVideoForm().filter(b => b[0] !== "vFile")); }));

// ------------------------------------------------------------------ events
function onJobEvent(d, replay) {
  if (d.kind === "setup" || d.kind === "preview") {
    if (S.run.jobId !== d.job) { S.run = newRun(d.kind, S.target, d.job); $("#netLog").innerHTML = ""; }
    if (d.ev.type === "decided") S.run.profile = d.ev.profile;
    onNetEvent(d.ev, replay);
  } else if (d.kind === "start") {
    if (S.start.jobId !== d.job) S.start = newStart(d.job);
    onStartEvent(d.ev, replay);
  } else if (d.kind === "deploy") {
    if (d.ev.type === "log") appendLog($("#deployLog"), d.ev);
    if (d.ev.type === "sudo_failed") toast(t("The Jetson did not accept the sudo password."), "bad");
  }
}
function dispatch(d) {
  switch (d.type) {
    case "hello": case "status": onStatus(d); break;
    case "traffic": onTraffic(d); break;
    case "job_start":
      S.job = d.job;
      if ((d.job.kind === "setup" || d.job.kind === "preview") && S.run.jobId !== d.job.id) { S.run = newRun(d.job.kind, S.target, d.job.id); $("#netLog").innerHTML = ""; renderRun(); }
      if (d.job.kind === "start" && S.start.jobId !== d.job.id) { S.start = newStart(d.job.id); S.start.steps.find = "active"; renderSeq(); }
      renderChips(); renderButtons(); renderStartChip();
      break;
    case "job": onJobEvent(d, false); break;
    case "job_end":
      S.job = d.job;
      if (d.job.kind === "setup" || d.job.kind === "preview") finishRun(d.job);
      if (d.job.kind === "start") finishStart(d.job);
      if (d.job.kind === "deploy") appendLog($("#deployLog"), { c: d.job.exitCode === 0 ? "Green" : "Red", t: d.job.exitCode === 0 ? "Done." : `Ended with exit code ${d.job.exitCode}.` });
      renderChips(); renderButtons(); renderStartChip();
      break;
    case "iperf": onIperf(d); break;
    case "iperf_state": onIperfState(d); break;
    case "sudo": S.sudo = d.set; renderMini(); break;
    case "history": if (S.page === "history") loadHistory(); break;
    case "video": onVideo(d); break;
    case "linkcheck": setLinkCheck(d.state); break;
  }
}

async function loadInfo() {
  const info = await getJson("/api/info");
  S.config = info.config;
  S.sudo = info.sudo;
  S.iperf = info.iperf;
  if (info.traffic) { S.traffic.hist = []; setTrafficInfo(info.traffic); renderLive(); }
  $("#srvLog").innerHTML = "";
  (info.iperfLines || []).forEach(x => appendLog($("#srvLog"), { t: x }));
  if (info.video) setVideoState(info.video, true);
  if (info.linkcheck) setLinkCheck(info.linkcheck);
  const j = info.job;
  if (j) {
    S.job = j;
    let lastPrompt = null;
    (j.events || []).forEach((ev, i) => {
      onJobEvent({ type: "job", job: j.id, kind: j.kind, ev }, true);
      if (ev.type === "prompt") lastPrompt = { ev, i };
    });
    if (j.kind === "setup" || j.kind === "preview") {
      if (!j.running) finishRun(j); else renderRun();
      // A question that is still waiting for its answer (the run has written nothing after it).
      if (j.running && lastPrompt && lastPrompt.i === j.events.length - 1) showPrompt(lastPrompt.ev);
    }
    if (j.kind === "start") {
      if (!j.running) finishStart(j);
      if (j.running && lastPrompt && lastPrompt.i === j.events.length - 1) showPrompt(lastPrompt.ev);
      renderSeq();
    }
  }
  renderSeq();
}

function connect() {
  const es = new EventSource("/api/events");
  let wasDown = false;
  es.onopen = () => {
    S.connected = true;
    renderMini();
    if (wasDown) { wasDown = false; loadInfo().catch(() => {}); }
  };
  es.onmessage = m => { try { dispatch(JSON.parse(m.data)); } catch (err) { console.error(err); } };
  es.onerror = () => { S.connected = false; wasDown = true; renderMini(); };
}

// ------------------------------------------------------------------ start
translateStatic(document.body);
renderTools();
setFold(S.railPref);
renderMini();
renderSeq();
renderLive();
renderVideoForm();
renderVideoState();
renderVideoLive();
loadInfo().catch(fail).finally(connect);

// Long pauses (1.2): list the long pauses of one interview, set how long a
// pause has to be to count and how much of it stays, keep any pause whole.
// The faders work live (pauses-core.js, same rule as the Python). SAVE CHOICES
// stores them in report/pauses.json; Export (the same key as on every page) then
// makes the Final Cut file with the ums and the long pauses cut in one pass.
// 1.2 (27 Dec 2026).
"use strict";
document.getElementById("topbar").innerHTML = TOP;
const $ = id => document.getElementById(id);
const NAME = document.querySelector('meta[name="fc-interview"]').content;
const PC = window.PausesCore;
const TRI = '<svg class="tri" viewBox="0 0 9 10"><path d="M0 0L9 5L0 10z"/></svg>';

themeSwitch(document.documentElement.className === "dark" ? "dark" : "light");
const PAGES = pageKeys("pauses");
exportKey(() => D && D.blank ? "" : NAME, text => warn({text, keys: [["OK", () => warn(null)]]}),
          () => dirty ? "You have changes that aren't saved: press Save choices first, then Export." : null);
document.querySelector(".row1").insertAdjacentHTML("beforeend", `<span class="where">${esc(NAME)}</span>`);

let D = null;          // page data from the server
let S = null;          // settings shown (moved by the faders)
let C = {};            // choices: id -> "keep"
let filter = "all", dirty = false, busy = false;
let touched = false;   // settings moved before the pauses were found: kept when Find finishes

// Nothing on this page is ever greyed out (Wayne, 27 Dec): a key that can't do
// anything yet says what to do first instead.
const BLANK = {found: false, words: false, audio: [], blank: true, ranges: {over: [1, 8], keep_s: 5},
  settings: {preset: "natural", over: 2, keep_frames: 25, fps: 25, between: true, on: false}};
function tell(text, extra) {
  warn({text, keys: [...(extra || []), ["OK", () => warn(null)]]});
  $("warn").scrollIntoView({block: "nearest"});
}
const CHOOSE = "Choose an interview on Home first.";
function notYet() {   // no pauses listed yet: say so instead of hiding or greying the key
  if (!D) return true;
  if (!D.found) tell(D.blank ? CHOOSE : "Press Find long pauses first.");
  return !D.found;
}
function tellOff() {
  tell("Trim long pauses is off, so every pause stays whole. Switch it on to choose which ones to trim.",
    [["Switch it on", () => { warn(null); S.on = true; changed(); }]]);
}

const fmtTime = s => { s = Math.max(0, s); const m = Math.floor(s / 60), x = Math.floor(s % 60);
  return `${String(m).padStart(2, "0")}:${String(x).padStart(2, "0")}`; };
const sec = v => (Math.round(v * 10) / 10).toFixed(1);

function warn(w) {
  if (!w) { $("warn").hidden = true; return; }
  if (w.display) $("d-msg").textContent = w.display;
  $("warn-text").textContent = w.text || "";
  $("warn-keys").innerHTML = "";
  (w.keys || []).forEach(([label, fn]) => {
    const b = document.createElement("button");
    b.className = "key"; b.textContent = label;
    b.addEventListener("click", () => { tap(b); fn(); });
    $("warn-keys").appendChild(b);
  });
  $("warn").hidden = false;
}

function msg(t) { $("d-msg").textContent = t; }

async function load() {
  const st = await api("/api/state");
  if (!st.error) claudeToggle(st.claude_on, warn);
  const slot = (st.slots || []).find(x => x && x.name === NAME);
  PAGES.set(NAME, !!(slot && (slot.status === "REVIEW" || slot.status.startsWith("CUT"))));
  if (!NAME) return blank();
  const d = await api("/api/pauses/" + encodeURIComponent(NAME));
  if (d.error && d._status === 404) return blank(`“${NAME}” isn't in your Filler Cutter Files folder.`);
  if (d.error) return warn({display: "⚠ CAN'T OPEN", text: d.error});
  D = d; S = Object.assign({}, d.settings); C = Object.assign({}, d.choices || {});
  dirty = touched = false;
  setFaders();
  render();
}

// ---------------------------------------------------------------- faders
function keepMax() { return PC.frames(D.ranges.keep_s, S.fps); }

function setFaders() {
  const km = keepMax();
  $("keep").max = km;
  $("over").min = Math.round(D.ranges.over[0] * 10);
  $("over").max = Math.round(D.ranges.over[1] * 10);
  ticks($("over"), [1, 2, 4, 6, 8].map(v => [(v - D.ranges.over[0]) / (D.ranges.over[1] - D.ranges.over[0]), v + " s"]));
  ticks($("keep"), [[0, "0"], [0.1, "½ s"], [0.2, "1 s"], [0.4, "2 s"], [1, "5 s"]]);
}

function ticks(input, list) {
  const box = input.nextElementSibling;
  box.innerHTML = list.map(([f, t]) => `<span style="left:calc(9px + (100% - 18px) * ${f})">${t}</span>`).join("");
}

$("over").addEventListener("input", e => { if (!D) return; S.over = Number(e.target.value) / 10; S.preset = PC.presetName(S); changed(); });
$("keep").addEventListener("input", e => { if (!D) return; S.keep_frames = Number(e.target.value); S.preset = PC.presetName(S); changed(); });
document.querySelectorAll("[data-preset]").forEach(k => k.addEventListener("click", () => {
  if (!D) return;
  const p = k.dataset.preset;
  if (p === "custom") { if (S.preset !== "custom") { tap(k); } return; }
  S = PC.applyPreset(S, p); changed();
}));
// Trim long pauses: off until you turn it on; off, Export leaves every pause as it is
$("on").addEventListener("click", () => { if (!D) return; S.on = !S.on; changed(); });
$("between").addEventListener("click", () => { if (!D) return; S.between = !S.between; changed(); });

function changed() { if (D.found) dirty = true; else touched = true; render(); }

// ---------------------------------------------------------------- rows
function rowsNow() { return PC.listed(D.candidates || [], S, C); }

function whoChip(w) {
  if (!w) return `<span class="who none">?</span>`;
  return `<span class="who${String(w).toLowerCase() === "host" ? " host" : ""}">${esc(w)}</span>`;
}

function bar(r) {
  // the pause drawn to scale (8 s = full width): kept part solid, trimmed part hatched
  const full = 8, w = Math.min(r.len, full) / full * 100;
  if (r.choice === "keep" || !S.on) return `<span class="pbar"><span class="pb" style="width:${w}%"><i class="k" style="width:100%"></i></span></span>`;
  const a = (r.cut[0] - r.start) / r.len * 100, b = (r.cut[1] - r.start) / r.len * 100;
  return `<span class="pbar"><span class="pb" style="width:${w}%"><i class="k" style="width:${a}%"></i>`
    + `<i class="t" style="width:${b - a}%"></i><i class="k" style="width:${100 - b}%"></i></span></span>`;
}

function rowHTML(r) {
  const keep = r.choice === "keep" || !S.on;
  const who = r.between ? `${whoChip(r.who_before)}<span class="pz-arrow">›</span>${whoChip(r.who_after)}` : whoChip(r.who_before);
  const what = keep ? `<b>${sec(r.len)} s</b>` : `<b>${sec(r.len)} s → ${sec(r.result)} s</b>`;
  const why = !S.on ? "not trimmed" : keep ? "kept whole" : r.between ? "between speakers" : "long pause";
  return `<tr data-id="${esc(r.id)}" class="${keep ? "kept" : ""}">
    <td class="tc">${fmtTime(r.start)}<small>#${r.n}</small></td>
    <td class="pz-who">${who}</td>
    <td class="wd">${what}<div class="why">${why}</div>${bar(r)}</td>
    <td class="cutc"><button class="key cut${keep ? "" : " down"}" data-act="trim" title="Lit: trim this pause. Off: keep it whole."><span class="led"></span>Trim</button></td>
    <td class="hear"><button class="key play orig" data-act="before">${TRI}Before</button><button class="key play" data-act="after">${TRI}After</button></td>
    <td class="ctx">…${esc(r.before.split(" ").slice(-6).join(" "))} <b>[${sec(r.len)} s]</b> ${esc(r.after.split(" ").slice(0, 6).join(" "))}…</td>
  </tr>`;
}

function render() {
  if (!D) return;
  const found = !!D.found;
  $("empty").hidden = found;
  // faders and keys
  $("over").value = Math.round(S.over * 10);
  $("keep").value = S.keep_frames;
  $("over-num").textContent = sec(S.over);
  $("keep-num").textContent = S.keep_frames;
  $("keep-sec").textContent = `frames · ${(S.keep_frames / S.fps).toFixed(S.keep_frames / S.fps < 1 ? 2 : 1)} s`;
  document.querySelectorAll("[data-preset]").forEach(k => k.classList.toggle("down", k.dataset.preset === S.preset));
  $("between").classList.toggle("down", S.between !== false);
  $("on").classList.toggle("down", !!S.on);
  $("on-note").textContent = S.on ? (found ? "On: Export also trims the pauses below." : "On: Export also trims the pauses, once they're found and saved.") : "Off: Export leaves every pause as it is.";
  document.querySelectorAll("[data-f]").forEach(k => k.classList.toggle("down", k.dataset.f === filter));
  if (!found) {
    ["f-all", "f-trim", "f-keep", "f-between"].forEach(i => { $(i).textContent = "0"; });
    ["d-listed", "d-trim", "d-kept", "d-saves"].forEach(i => { $(i).textContent = "--"; });
    $("rows").innerHTML = ""; $("none").hidden = true;
    if (!D.blank) $("empty-text").textContent = !D.words ? "The transcript isn't ready yet. Run this interview on page 1 first."
      : !D.audio.length ? "There's no timeline audio (WAV) in this interview's folder."
      : "No pauses found yet for this interview. It takes a few seconds.";
    if (!busy) msg(D.blank ? "NO INTERVIEW LOADED" : "PRESS FIND LONG PAUSES");
    return;
  }
  // rows
  const rows = rowsNow();
  const trims = r => !!S.on && r.choice !== "keep";
  const trim = rows.filter(trims);
  const saves = trim.reduce((t, r) => t + r.len - r.result, 0);
  $("d-listed").textContent = rows.length;
  $("d-trim").textContent = trim.length;
  $("d-kept").textContent = rows.length - trim.length;
  $("d-saves").textContent = saves < 60 ? sec(saves) + "s" : clock(saves);
  $("f-all").textContent = rows.length;
  $("f-trim").textContent = trim.length;
  $("f-keep").textContent = rows.length - trim.length;
  $("f-between").textContent = rows.filter(r => r.between).length;
  const shown = rows.filter(r => filter === "all" || (filter === "trim" && trims(r))
    || (filter === "keep" && !trims(r)) || (filter === "between" && r.between));
  stopPlay();
  $("rows").innerHTML = shown.map(rowHTML).join("");
  $("none").hidden = rows.length > 0;
  if (!busy) msg(dirty ? "UNSAVED CHANGES" : !S.on ? "TRIMMING IS OFF" : `${S.preset.toUpperCase()} · OVER ${sec(S.over)} S · KEEP ${S.keep_frames} FR`);
}

document.querySelectorAll("[data-f]").forEach(k => k.addEventListener("click", () => { filter = k.dataset.f; render(); }));

$("rows").addEventListener("click", e => {
  const b = e.target.closest("[data-act]");
  if (!b) return;
  const id = b.closest("tr").dataset.id;
  const r = rowsNow().find(x => x.id === id);
  if (!r) return;
  if (b.dataset.act === "trim") {
    if (!S.on) return tellOff();
    if (r.choice === "keep") delete C[id]; else C[id] = "keep";
    changed(); return;
  }
  play(r, b.dataset.act, b);
});

$("trim-all").addEventListener("click", e => { tap(e.currentTarget); if (notYet()) return; if (!S.on) return tellOff(); rowsNow().forEach(r => { delete C[r.id]; }); changed(); });
$("keep-all").addEventListener("click", e => { tap(e.currentTarget); if (notYet()) return; if (!S.on) return tellOff(); rowsNow().forEach(r => { C[r.id] = "keep"; }); changed(); });

// ---------------------------------------------------------------- listening
let actx = null, playing = null;
const buffers = {};

async function clipBuffer(r) {
  if (!r.clip) throw new Error("The clip for this pause is missing. Press Find again.");
  if (buffers[r.clip]) return buffers[r.clip];
  const url = "/files/" + encodeURIComponent(NAME) + "/review/clips/" + encodeURIComponent(r.clip);
  const res = await fetch(url);
  if (!res.ok) throw new Error("The clip for this pause is missing. Press Find again.");
  actx = actx || new (window.AudioContext || window.webkitAudioContext)();
  buffers[r.clip] = await actx.decodeAudioData(await res.arrayBuffer());
  return buffers[r.clip];
}

function stopPlay() {
  if (!playing) return;
  playing.srcs.forEach(s => { try { s.onended = null; s.stop(); } catch (e) { /* already stopped */ } });
  playing.key.classList.remove("down");
  playing = null;
}

async function play(r, which, key) {
  const again = playing && playing.key === key;
  stopPlay();
  if (again) return;
  let buf;
  try { buf = await clipBuffer(r); }
  catch (e) { return tell(e.message); }
  if (actx.state === "suspended") await actx.resume();
  const t = actx.currentTime + 0.03, srcs = [];
  const part = (from, to, at) => {
    if (to <= from) return;
    const s = actx.createBufferSource();
    s.buffer = buf; s.connect(actx.destination);
    s.start(at, from, to - from); srcs.push(s);
  };
  const end = buf.duration;
  if (which === "before" || !S.on || r.choice === "keep") part(0, end, t);  // kept whole: After sounds the same
  else {
    // After: skip the part the trim takes out
    const a = Math.max(0, r.cut[0] - r.clip_start), b = Math.min(end, r.cut[1] - r.clip_start);
    part(0, a, t); part(b, end, t + a);
  }
  if (!srcs.length) return;
  srcs[srcs.length - 1].onended = () => { if (playing && playing.key === key) stopPlay(); };
  key.classList.add("down");
  playing = {key, srcs};
}

// ---------------------------------------------------------------- saving
async function save() {
  const r = await api("/api/pauses/" + encodeURIComponent(NAME),
    {settings: {preset: S.preset, over: S.over, keep_frames: S.keep_frames, between: S.between !== false, on: !!S.on}, choices: C});
  if (r.error) { warn({display: "⚠ NOT SAVED", text: r.error, keys: [["OK", () => warn(null)]]}); return false; }
  S = Object.assign({}, r.settings); C = Object.assign({}, r.choices);
  dirty = false; render();
  return true;
}

$("save").addEventListener("click", async e => {
  const b = e.currentTarget; if (busy || !D) return;
  if (!D.found) { tap(b); return tell(D.blank ? CHOOSE : "Press Find long pauses first, then save your choices."); }
  b.classList.add("down"); busy = true;
  try { if (await save()) { msg("SAVED"); setTimeout(() => { if (!dirty) render(); }, 2500); } }
  finally { busy = false; b.classList.remove("down"); }
});

async function find() {
  if (busy || !D) return;
  if (D.blank) return tell(CHOOSE);
  if (!D.words) return tell("The transcript isn't ready yet. Run this interview on Home first.");
  if (!D.audio.length) return tell("There's no timeline audio (WAV) in this interview's folder.");
  busy = true; warn(null); msg("FINDING LONG PAUSES…");
  $("find").classList.add("down"); $("find").disabled = true;
  try {
    const d = await api("/api/pauses/" + encodeURIComponent(NAME) + "/find", {});
    if (d.error) return warn({display: "⚠ FIND FAILED", text: d.error, keys: [["OK", () => warn(null)]]});
    D = d; S = touched ? Object.assign({}, S, {fps: d.settings.fps}) : Object.assign({}, d.settings);
    C = Object.assign({}, d.choices || {}); dirty = touched; touched = false;
    Object.keys(buffers).forEach(k => delete buffers[k]);
    setFaders();
  } finally { busy = false; $("find").classList.remove("down"); render(); }
}
$("find").addEventListener("click", find);
$("refind").addEventListener("click", () => {
  if (dirty && !confirm("Find again? Your unsaved changes on this page will be lost.")) return;
  find();
});

// leaving with unsaved changes (page keys, closing the tab)
window.pageLeave = () => {
  if (dirty && !confirm("Leave without saving your pause choices?")) return false;
  dirty = false; return true;
};
window.addEventListener("beforeunload", e => { if (dirty) { e.preventDefault(); e.returnValue = ""; } });

// 1.2: the Long pauses page before any interview has been chosen (like the blank Review page)
function blank(note) {
  D = BLANK; S = Object.assign({}, D.settings); C = {}; dirty = touched = false;
  setFaders();
  render();
  $("empty-text").innerHTML = (note ? esc(note) + "<br>" : "") +
    "Choose an interview on <b>Home</b> first. Once its review is ready, its long pauses are listed here.";
}

load();

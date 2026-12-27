// Review screen. The row logic below (bar, base, isAuto, fsOn, status, willCut,
// chosen, kept, the counting, and the lists SAVE sends) is copied unchanged from
// fillercut/review.py's page, so counts and choices match the tested page exactly.
"use strict";
document.getElementById("topbar").innerHTML = TOP;
const $ = id => document.getElementById(id);
const NAME = document.querySelector('meta[name="fc-interview"]').content;
const player = $("player");
let DATA = null, ROWS = [], GROUPS = [], ROLES = false, MAXLK = 0.8;
let sl = [], lks = [], filter = "all", playing = null, dirty = false, made = null;
let BLANK = false;  // 1.1 (17 Dec): no interview loaded: placeholder rows, nothing to play or save

// ---- copied from the old page (unchanged) ----
function bar(fr) {
  const n = Math.min(10, Math.round(fr));
  let h = ""; for (let i = 0; i < 10; i++) h += `<i class="${i < n ? "q" : ""}"></i>`;
  return `<span class="bar" title="${fr} frames">${h}</span>`;
}
const gi = r => Math.max(0, GROUPS.findIndex(g => g.key === (r.who || "")));
function base(r) {
  // what the tool does on its own at the current settings
  const k = gi(r), N = +sl[k].value, lk = lks[k];
  if (r.fs) return (fsOn(r) && (r.cut || r.forced)) ? "fs" : "label";
  const ok = r.found && r.cut && !r.clash && !r.hiss && r.clear >= N;
  return r.check ? ((lk.checked && ok && r.dur <= MAXLK) ? "likely" : "check")
                 : (ok ? "cut" : "mark");
}
const isAuto = st => st === "cut" || st === "likely";
const fsOn = r => !!(r.approved || r.force === true);
function status(r) {
  // the list a row sits in: an auto cut you switched off moves to Marker / Listen
  const st = base(r);
  if (isAuto(st) && r.force === false) return r.check ? "check" : "mark";
  return st;
}
function willCut(r) {
  const b = base(r);
  return isAuto(b) ? r.force !== false : (r.force === true && !!r.forced && !r.fs);
}
const chosen = r => !r.fs && r.force === true && !!r.forced && !isAuto(base(r));
const kept = r => !r.fs && r.force === false && isAuto(base(r));
// ---- end of the copied logic ----

const KIND = {cut: "Auto cut", likely: "Likely um", mark: "Marker", check: "Listen", fs: "False start cut", label: "Labelled"};
const FILTERS = [["all", "All"], ["cut", "Auto cut"], ["likely", "Likely um"], ["mark", "Marker"], ["check", "Listen"],
                 ["chosen", "Cut"], ["fsall", "False starts"], ["foreign", "Not English"]];
const TRI = `<svg class="tri" viewBox="0 0 9 10"><polygon points="0,0 9,5 0,10"/></svg>`;
const clipUrl = src => `/files/${encodeURIComponent(NAME)}/review/clips/${encodeURIComponent(src.replace(/^clips\//, ""))}`;
const cutsRow = r => r.fs ? status(r) === "fs" : willCut(r);

function kindText(r, st) {
  if (BLANK) return "";
  if (r.foreign) return st === "fs" ? "Not English · cut" : (r.cut ? "Not English · kept" : "Not English · no clean cut");
  if (r.fs) return st === "fs" ? "False start · cut" : "False start · labelled";
  let t = KIND[st];
  if (chosen(r)) t += " · Cut";
  if (kept(r)) t += " · Not cut";
  if (!r.found) t += " · no clear sound";
  else t += ` · ${r.before} / ${r.after} fr`;
  return t;
}

function rowHtml(r, i) {
  const who = ROLES ? `<td><span class="who ${r.who === "Host" ? "host" : r.who === "Guest" ? "" : "none"}${r.who_unsure ? " unsure" : ""}" title="Click to switch Host / Guest">${esc(r.who || "—")}</span></td>` : "";
  const word = r.fs ? `<b>“${esc(r.word)}” → ${esc(r.restart)}</b>` : `<b>${esc(r.word)}</b>`;
  const notes = r.fs
    ? (r.cut ? "" : `<div class="note">can't cut cleanly: ${esc(r.problem || "")}</div>`) + (r.why ? `<div class="why">${esc(r.why)}</div>` : "")
    : (r.clash ? `<div class="note">overlaps “${esc(r.clash)}”: never cut</div>` : "")
      + (r.hiss && !r.clash ? `<div class="note">hissy consonant in the sound: may be a word, never cut</div>` : "");
  const ctx = esc(r.context).replace(/\[(.*?)\]/, "<b>[$1]</b>");
  return `<tr class="r" data-i="${i}">
    <td class="tc">${esc(r.tc)}<small>#${r.n}</small></td>${who}
    <td class="wd">${word}<div class="lbl kind"></div>${notes}</td>
    <td><button class="key cut"><span class="led"></span>Cut</button></td>
    <td class="hear"><button class="key play orig" data-src="${esc(r.orig)}">${TRI}Original</button><button class="key play after">${TRI}<span>If Cut</span></button></td>
    <td class="ctx">${ctx}</td></tr>`;
}

function render() {
  sl.forEach((x, k) => { document.querySelector(`[data-v="${k}"]`).textContent = x.value; });
  // like the Claude toggle: on = raised with the light on; off = pushed in, light off
  lks.forEach((x, k) => { const key = document.querySelector(`[data-lkkey="${k}"]`);
    key.classList.toggle("down", !x.checked); key.title = (x.checked ? "On: cuts" : "Off: keeps") + ` short sounds with no word, standing alone, up to ${MAXLK} s`; });
  const c = {cut: 0, likely: 0, mark: 0, check: 0, chosen: 0, fs: 0, label: 0, fsall: 0, foreign: 0, all: ROWS.length};
  let cuts = 0, marks = 0, fsCut = 0, saved = 0;
  $("rows").querySelectorAll("tr").forEach(tr => {
    const r = ROWS[+tr.dataset.i], st = status(r); c[st]++;
    if (chosen(r)) c.chosen++;
    const fsRow = st === "fs" || st === "label";
    if (fsRow && !r.foreign) c.fsall++;
    if (r.foreign) c.foreign++;
    tr.querySelector(".kind").textContent = kindText(r, st);
    // Cut key and the second play key, as on the old page
    const auto = !r.fs && isAuto(base(r));
    const src = r.fs ? (r.cut || r.forced) : (auto ? r.cut : r.forced);
    const on = !!src && (r.fs ? fsOn(r) : willCut(r));
    const fb = tr.querySelector(".key.cut");
    fb.classList.toggle("down", on);
    const after = tr.querySelector(".key.after");
    after.dataset.src = src || "";
    after.querySelector("span").textContent = on ? "After Cut" : "If Cut";
    // display numbers (live estimate)
    if (cutsRow(r)) {
      cuts++;
      saved += r.fs ? (r.cut ? r.cut_len : r.forced_len) || 0 : (auto && r.force !== false ? r.cut_len : r.forced_len) || 0;
      if (r.fs && !r.foreign) fsCut++;
    } else if (!r.fs || st === "label") marks++;
    const show = filter === "all" || filter === st || (filter === "chosen" && chosen(r))
                 || (filter === "fsall" && fsRow && !r.foreign) || (filter === "foreign" && r.foreign);
    tr.classList.toggle("hidden", !show);
  });
  if (!made && !BLANK) {
    $("n-cuts").textContent = cuts;
    $("n-marks").textContent = marks;
    $("n-fs").textContent = fsCut;
    $("n-saved").textContent = clock(saved);
    $("n-len").textContent = clock((DATA.timeline_s || 0) - saved);
  }
  $("filters").querySelectorAll(".key").forEach(b => {
    b.classList.toggle("down", b.dataset.f === filter);
    b.querySelector("b").textContent = BLANK ? 0 : c[b.dataset.f];
  });
  window.COUNTS = c;  // for the parity check
}

// a row with no clean cut keeps its Cut and If Cut keys (nothing is hidden or greyed, 27 Dec): they say why
function noCut(r) {
  const why = r.clash ? `it overlaps “${r.clash}”` : r.fs && r.problem ? r.problem
    : r.hiss ? "the sound may be part of a word" : "there's no clear sound to cut";
  say(`#${r.n} can't be cut cleanly: ${why}. It stays in, with a marker.`, [["OK", () => say(null)]]);
  $("warn").scrollIntoView({block: "nearest"});
}

function choices() {
  // the same lists the old page's "Copy setting for Claude" line used
  const fsCut = ROWS.filter(r => r.fs && !r.foreign && fsOn(r) && (r.cut || r.forced)).map(r => r.n);
  const dkOn = ROWS.filter(r => r.foreign && fsOn(r) && (r.cut || r.forced)).map(r => r.n);
  const moved = {};
  ROWS.filter(r => r.was !== undefined && r.who !== r.was).forEach(r => { moved[r.n] = r.who; });
  const settings = GROUPS.map((g, k) => ({
    who: g.key, frames: +sl[k].value, likely: lks[k].checked,
    speaker: g.saved || g.key || (g.label !== "this speaker" ? g.label : DATA.host_as)}));
  return {build: DATA.build, settings, who: moved, fs_cut: fsCut, dk_on: dkOn,
          cut: ROWS.filter(chosen).map(r => r.n), dont_cut: ROWS.filter(kept).map(r => r.n)};
}

function say(text, keys) {
  const box = $("warn");
  if (!text) { box.hidden = true; return; }
  box.hidden = false;
  $("warn-text").textContent = text;
  const k = $("warn-keys"); k.innerHTML = "";
  (keys || []).forEach(([label, fn]) => {
    const b = document.createElement("button");
    b.className = "key small"; b.textContent = label;
    b.addEventListener("click", async () => { b.classList.add("down"); try { await fn(); } finally { b.classList.remove("down"); } });
    k.appendChild(b);
  });
}

function changed() {
  if (made) say(null);  // the last Make's result no longer matches the screen
  made = null;
  if (BLANK) { render(); return; }
  dirty = true;
  $("foot-note").textContent = "Not saved yet";
  render();
}

async function load() {
  if (!NAME) return blank();
  const d = await api("/api/review/" + encodeURIComponent(NAME));
  if (d.error && d._status === 404) return blank(`“${NAME}” has no review yet: go to Home, choose it and press START.`);
  if (d.error) { say(d.error, [["Back to interviews", () => { location.href = "/"; }]]); return; }
  setup(d);
  dirty = false;
  $("foot-note").textContent = d.slot && d.slot.status.startsWith("CUT") ? `Last made: ${d.made[d.made.length - 1] || ""}` : "";
}

// 1.1 (17 Dec): the Review page before any interview has been run, as in "blank mock-up v3":
// the same rows as after a run, with 00:00:00:00 timecodes and "(text appears here)", plus how to start.
async function blank(note) {
  BLANK = true;
  const st = await api("/api/state");
  const g = key => ({key, label: key, saved: null, n: 2, likely: true});
  const rows = [0, 1, 2, 3, 4, 5].map(i => ({n: i + 1, tc: "00:00:00:00", word: "(text appears here)",
    context: "(text appears here)", check: false, found: false, cut: null, forced: "-", orig: "-", force: null,
    who: i % 2 ? "Guest" : "Host", who_unsure: false}));
  setup({title: "Review", rows, groups: [g("Host"), g("Guest")], timeline_s: 0, max_likely: 0.8,
         theme: st.theme || "light", claude_on: st.claude_on !== false});
  document.title = "Filler Cutter · review";
  ["n-cuts", "n-marks", "n-fs"].forEach(id => { $(id).textContent = "–"; });
  ["n-saved", "n-len"].forEach(id => { $(id).textContent = "--:--"; });
  document.querySelector(".display.wide").insertAdjacentHTML("beforeend",
    `<div class="dline" style="justify-content:center"><span class="seg" style="font-size:15px">NO INTERVIEW LOADED</span></div>`);
  document.querySelectorAll(".person").forEach(p => p.insertAdjacentHTML("beforeend",
    `<div class="hint">Frames of quiet needed before and after an um before it is cut. Higher = fewer, safer cuts. “Cut likely ums” also cuts short sounds with no word.</div>`));
  $("filters").insertAdjacentHTML("afterend", `<div class="hint">The keys sort the list: Auto cut (clean, cut for you) · Likely um · Marker (left in, marked in Final Cut) · Listen (check by ear) · False starts · Not English.</div>`);
  document.querySelector("table.rows").classList.add("blank");
  $("empty").outerHTML = `<div class="startcard"><h3>Nothing to review yet</h3><ol>
    <li>Put the interview's Final Cut XML and its WAV files in a folder inside <b>Movies › Filler Cutter Files</b>.</li>
    <li>Go to <b>Home</b>, choose that interview and press <b>START</b>.</li>
    <li>When it's done, the ums appear here. Press <b>Cut</b> to cut one or leave it up to keep it, play <b>Original</b> / <b>If Cut</b> to hear the difference, then <b>Save choices</b> and <b>Export</b>.</li></ol>
    <div class="keys"><a class="key" href="/">Go to Interviews</a><button class="key" id="open-files">Open Filler Cutter Files</button></div></div>`;
  $("open-files").addEventListener("click", e => { tap(e.currentTarget); api("/api/reveal", {}); });
  $("foot-note").textContent = "Placeholder rows: replaced once an interview is uploaded";
  dirty = false;
  if (note) say(note);
}

function setup(d) {
  DATA = d; ROWS = d.rows; GROUPS = d.groups; MAXLK = d.max_likely || 0.8;
  ROLES = GROUPS.some(g => g.key);
  document.title = "Filler Cutter · " + d.title;
  themeSwitch(d.theme);
  claudeToggle(d.claude_on, w => say(w && w.text, w && w.keys));
  const row1 = document.querySelector(".row1");
  pageKeys("review").set(NAME, !BLANK);
  row1.insertAdjacentHTML("beforeend", `<span class="spacer"></span>`);
  $("volrow").innerHTML = `<div class="vol" title="Clip volume: the middle is the normal level. Boost goes up to +12 dB for a quiet source, with a limiter that keeps peaks below full scale."><div class="lbl">Volume</div><div class="vline"><span class="num" id="vol-db"></span><span class="vtrack"><input class="fader" id="vol" type="range" min="0" max="100" step="1" aria-label="Clip volume"><span class="vtick" style="--p:.75">+6</span><span class="vtick" style="--p:1">+12</span></span></div></div>`;

  volStart();
  exportKey(() => BLANK ? "" : NAME, text => say(text),
            () => dirty ? "You have changes that aren't saved: press Save choices first, then Export." : null);
  $("people").innerHTML = GROUPS.map((g, k) => `
    <div class="person"><div class="hd"><span title="Frames of quiet a filler needs before and after it to be cut${g.saved ? ` (saved as ${esc(g.saved)})` : ""}. Fillers below this stay in, with a to-do marker.">${esc(g.label)}: Silent frames${g.saved ? ` <small>· ${esc(g.saved)}</small>` : ""}</span><span class="num" data-v="${k}"></span></div>
      <input class="fader s" type="range" min="0" max="25" step="1" value="${g.n}" aria-label="${esc(g.label)}: silent frames">
      <label class="key toggle likely" data-lkkey="${k}"><input type="checkbox" class="lk" ${g.likely ? "checked" : ""}><span class="led"></span>Cut likely ums</label></div>`).join("");
  if (GROUPS.length === 1) $("people").style.gridTemplateColumns = "minmax(0, 560px)";
  sl = [...document.querySelectorAll(".fader.s")];
  lks = [...document.querySelectorAll(".lk")];
  sl.forEach(x => x.addEventListener("input", changed));
  lks.forEach(x => x.addEventListener("change", changed));
  $("filters").innerHTML = FILTERS.map(([f, t]) => `<button class="key" data-f="${f}">${t} <b></b></button>`).join("");
  $("rows").innerHTML = ROWS.map(rowHtml).join("");
  $("empty").hidden = ROWS.length > 0;
  render();
}

$("filters").addEventListener("click", e => {
  const b = e.target.closest(".key"); if (!b) return;
  if (BLANK) { tap(b); return say("These keys sort the list once an interview's review is open."); }
  filter = b.dataset.f; render();
});

$("rows").addEventListener("click", e => {
  if (BLANK) { if (e.target.closest(".key, .who")) say("These are placeholder rows: run an interview from Home and its ums appear here."); return; }
  const fb = e.target.closest(".key.cut");
  if (fb) {
    const r = ROWS[+fb.closest("tr").dataset.i], auto = !r.fs && isAuto(base(r));
    if (!fb.closest("tr").querySelector(".key.after").dataset.src) { tap(fb); return noCut(r); }
    if (r.fs) { const on = fsOn(r); r.approved = !on; r.force = null; }
    else if (willCut(r)) r.force = auto ? false : null;
    else r.force = auto ? null : true;
    changed(); return;
  }
  const w = e.target.closest(".who");
  if (w) {
    const r = ROWS[+w.closest("tr").dataset.i];
    if (r.was === undefined) r.was = r.who;
    r.who = r.who === "Host" ? "Guest" : "Host";
    w.textContent = r.who;
    w.className = "who " + (r.who === "Host" ? "host" : "") + (r.who !== r.was ? " changed" : "");
    changed(); return;
  }
  const b = e.target.closest(".key.play"); if (!b) return;
  if (!b.dataset.src) { tap(b); return noCut(ROWS[+b.closest("tr").dataset.i]); }
  if (playing === b) { player.pause(); b.classList.remove("down"); playing = null; return; }
  if (playing) playing.classList.remove("down");
  volWire();  // inside the click, so the browser lets the sound through
  player.src = clipUrl(b.dataset.src);
  player.play().catch(() => { b.classList.remove("down"); playing = null; });
  b.classList.add("down"); playing = b;
});
// ---- clip volume (16 Dec): middle = the normal level; -18 dB down to +12 dB up (for a quiet source), with a limiter ----
const VOL_KEY = "fc-review-volume";
let volCtx = null, volGain = null;
function volDb(v) { return v <= 50 ? -18 * (50 - v) / 50 : 12 * (v - 50) / 50; }
function volApply() {
  const v = Number($("vol").value), db = volDb(v);
  $("vol-db").textContent = (db > 0 ? "+" : "") + db.toFixed(Math.abs(db) < 10 ? 1 : 0).replace(/\.0$/, "") + " dB";
  if (volGain) volGain.gain.value = Math.pow(10, db / 20);
  try { localStorage.setItem(VOL_KEY, String(v)); } catch (e) {}
}
function volWire() {
  // routed through Web Audio once, on the first play (a click), so the boost can pass 100%
  if (volCtx) { if (volCtx.state === "suspended") volCtx.resume(); return; }
  try {
    volCtx = new AudioContext();
    const src = volCtx.createMediaElementSource(player);
    volGain = volCtx.createGain();
    const lim = volCtx.createDynamicsCompressor();  // a limiter: peaks stay below full scale
    lim.threshold.value = -1; lim.knee.value = 0; lim.ratio.value = 20; lim.attack.value = 0.002; lim.release.value = 0.1;
    src.connect(volGain); volGain.connect(lim); lim.connect(volCtx.destination);
    volApply();
  } catch (e) { volCtx = null; }
}
function volStart() {
  let v = 50;
  try { const s = Number(localStorage.getItem(VOL_KEY)); if (s >= 0 && s <= 100 && localStorage.getItem(VOL_KEY) !== null) v = s; } catch (e) {}
  $("vol").value = v;
  volApply();
  $("vol").addEventListener("input", volApply);
  $("vol").addEventListener("dblclick", () => { $("vol").value = 50; volApply(); });
}
player.addEventListener("play", volWire);
player.addEventListener("ended", () => { if (playing) playing.classList.remove("down"); playing = null; });
player.addEventListener("error", () => { if (playing) playing.classList.remove("down"); playing = null; say("That clip couldn't be played."); });

async function press(btn, fn) {
  if (btn.classList.contains("down")) return;
  btn.classList.add("down");
  try { await fn(); } finally { btn.classList.remove("down"); }
}

$("save").addEventListener("click", () => press($("save"), async () => {
  if (BLANK) return say("Nothing to save yet: run an interview from Home first.");
  const r = await api("/api/save/" + encodeURIComponent(NAME), choices());
  if (r.error) return say(r.error);
  dirty = false;
  ROWS.forEach(x => { delete x.was; });
  document.querySelectorAll(".who.changed").forEach(w => w.classList.remove("changed"));
  $("foot-note").textContent = "Choices saved";
  say("Choices saved. To make the Final Cut file, press Export (top right).");
}));


// 1.2: the page keys ask before leaving with unsaved choices
window.pageLeave = () => {
  if (dirty && !confirm("Leave without saving your choices?")) return false;
  dirty = false; return true;
};
window.addEventListener("beforeunload", e => { if (dirty) { e.preventDefault(); e.returnValue = ""; } });
load();

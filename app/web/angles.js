// Angle switching (page 3, its own page): which angle shows whom, how to cut, pacing;
// PREVIEW SHOT LIST and USE IN EXPORT (the main page's Export makes the file).
"use strict";
const $ = id => document.getElementById(id);
$("topbar").innerHTML = TOP;
const PAGES = pageKeys("angles");
const A = {name: null, data: null, c: null, busy: false};
exportKey(() => A.name, aSay, () => A.busy ? "Wait for the shot list to finish." : null);
const ROLE_LABEL = {"Two-shot": "Two-shot (both)"};
const PACE = [
  // key, title, help, min, max, step, shown as
  ["min_shot", "Shortest shot", "no shot shorter than this", 1, 4, 0.5, v => v.toFixed(1) + "s"],
  ["cutaway_min", "Cutaway length", "how long a variety shot holds", 2, 6, 0.5, v => `${v}–${v + 2}s`],
  ["cutaway_after", "Cutaway after", "speaker on screen at least this long", 3, 12, 1, v => v + "s"],
  ["lead_frames", "Switch lead", "cut just before the first word", 0, 6, 1, v => v + "fr"],
];

function aSay(text) { $("a-note").textContent = text; }

async function anglesOpen(name) {
  if (A.busy) return;
  $("log").hidden = true;
  if (!name) return showEmpty("No interview folder has a Final Cut project yet.");
  const r = await api("/api/angles/" + encodeURIComponent(name));
  A.name = name;
  PAGES.set(name, (A.ready || []).includes(name));
  if (r.error || !r.angles) return showEmpty(r.error || "Couldn't read this interview.");
  A.data = r; A.c = JSON.parse(JSON.stringify(r.choices));
  $("a-cut").textContent = r.cut;
  drawAngles();
  drawUse();
  aSay("");  // no standing note under the buttons; results and warnings still show here
}

// With no angles to show, every key and fader still shows, at its usual setting, and moves
// (27 Dec, Wayne: nothing hidden or greyed). Same defaults as angles.py.
const EMPTY = {roles: {}, mics: {}, mode: "variety", cover: {closeup: true, wide: true, listener: false},
  open_wide: true, both_wide: true, ignore_short: true,
  min_shot: 2, cutaway_min: 3, cutaway_max: 5, cutaway_after: 6, lead_frames: 2};
function showEmpty(msg) {
  A.data = {empty: msg, angles: [], roles: [], layouts: {}, choice: null, choices: EMPTY};
  A.c = JSON.parse(JSON.stringify(EMPTY)); A.layout = "";
  $("a-cut").textContent = "";
  drawAngles(); drawUse();
  $("a-cards").innerHTML = `<span class="muted">The interview's angles are listed here.</span>`;
  aSay(msg);
}
// true when there are no angles to work on, and says so under the keys
function nothingYet(b) {
  if (!A.data) return true;
  if (A.data.empty) { tap(b); aSay(A.data.empty); }
  return !!A.data.empty;
}

async function anglesStart() {
  const st = await api("/api/state");
  if (!st.error) { themeSwitch(st.theme); claudeToggle(st.claude_on);
    A.ready = (st.slots || []).filter(s => s && (s.status === "REVIEW" || s.status.startsWith("CUT"))).map(s => s.name); }
  const r = await api("/api/angles-list");
  const list = r.interviews || [];
  const want = new URLSearchParams(location.search).get("name");
  if (want && !list.includes(want)) list.unshift(want);
  $("a-pick").innerHTML = list.length ? list.map(n => `<option value="${esc(n)}">${esc(n)}</option>`).join("")
    : `<option value="">No interviews yet</option>`;
  const name = want || list[0] || "";
  $("a-pick").value = name;
  await anglesOpen(name);
}
$("a-pick").addEventListener("change", e => {
  history.replaceState(null, "", "/angles?name=" + encodeURIComponent(e.target.value));
  anglesOpen(e.target.value);
});

function drawAngles() {
  const d = A.data, c = A.c;
  $("a-cards").innerHTML = d.angles.filter(a => a.video).map(a => {
    const opts = d.roles.map(r => `<option value="${esc(r)}"${(c.roles[a.name] || "Not used") === r ? " selected" : ""}>${esc(ROLE_LABEL[r] || r)}</option>`).join("");
    return `<div class="acard"><div class="top2"><span class="aname">${esc(a.name)}</span><span title="${esc(a.files.join(", "))}">${esc(a.files.join(", "))}</span></div>
      <span class="sel"><select data-angle="${esc(a.name)}" aria-label="What angle ${esc(a.name)} shows">${opts}</select></span></div>`;
  }).join("");
  drawMics();
  $("a-pace").innerHTML = PACE.map(([k, title, help, lo, hi, step, show]) =>
    `<div><div class="hd"><span>${title}</span><span class="num" id="a-num-${k}">${show(Number(c[k]))}</span></div>
      <input class="fader" type="range" data-pace="${k}" min="${lo}" max="${hi}" step="${step}" value="${c[k]}" aria-label="${title}">
      <small>${help}</small></div>`).join("");
  const lay = $("a-layout"), names = Object.keys(d.layouts || {});
  lay.innerHTML = `<option value="">This interview</option>` + names.map(n => `<option value="${esc(n)}">${esc(n)} (saved)</option>`).join("");
  lay.value = A.layout || "";
  drawKeys();
}

// each mic is named by the person it belongs to: "4 · Host (DEMO PODCAST mic 1)"
function micLabel(a) {
  // the person this mic is set to, else the WAV's name
  const who = ["Host", "Guest"].find(w => A.c.mics[w] === a.name);
  return who || (a.video ? a.name : (a.files[0] || a.name));
}

function drawMics() {
  for (const who of ["Host", "Guest"]) {
    const el = $("a-mic-" + who);
    el.innerHTML = (who === "Guest" ? `<option value="">None (one person)</option>` : "") +
      A.data.angles.filter(a => a.audio).map(a => `<option value="${esc(a.name)}">${esc(micLabel(a))}</option>`).join("");
    if (!el.options.length) el.innerHTML = `<option value="">No mics yet</option>`;
    el.value = A.c.mics[who] || "";
  }
}

function drawKeys() {
  const c = A.c;
  document.querySelectorAll("[data-mode]").forEach(k => k.classList.toggle("down", k.dataset.mode === c.mode));
  document.querySelectorAll("[data-cover]").forEach(k => k.classList.toggle("down", !!(c.cover || {})[k.dataset.cover]));
  document.querySelectorAll("[data-opt]").forEach(k => k.classList.toggle("down", !!c[k.dataset.opt]));
}

function drawUse() {
  // a pair: whichever was chosen shows pushed in; both stay full orange
  const ch = A.data ? A.data.choice : null;
  $("a-use").classList.toggle("down", ch === true);
  $("a-off").classList.toggle("down", ch === false);
  $("a-use").textContent = ch === true ? "IN EXPORT ✓" : "USE IN EXPORT";
  $("a-off").textContent = ch === false ? "LEFT OUT ✓" : "LEAVE OUT OF EXPORT";
}

async function aRun(use) {
  const b = $(use ? "a-use" : "a-preview");
  if (A.busy || nothingYet(b)) return;
  A.busy = true; b.classList.add("down"); b.disabled = true;
  aSay("Working out the shots… (reading both mics)");
  try {
    const r = await api(`/api/angles/${encodeURIComponent(A.name)}/${use ? "use" : "preview"}`, A.c);
    if (r.error) { aSay("⚠ " + r.error); return; }
    const box = $("log");
    const pad = (s, n) => String(s).padEnd(n);
    box.textContent = r.summary + "\n\n" +
      r.shots.filter(s => s.angle).map(s => `${s.tc}  ${pad(s.seconds.toFixed(2) + "s", 8)} ${pad(s.angle, 16)} ${s.reason}`).join("\n") +
      (r.jump_cuts.length ? "\n\nJump cuts:\n" + r.jump_cuts.map(j => `${j.tc}  ${j.result}`).join("\n") : "") +
      (r.warnings.length ? "\n\n" + r.warnings.join("\n") : "");
    box.dataset.name = "angles:" + A.name; box.hidden = false;
    box.scrollIntoView({behavior: "smooth", block: "nearest"});
    A.data.use = r.use; if (use) A.data.choice = r.use; drawUse();
    aSay(use ? `${r.summary}. These angles are now in this interview's export: press Export (top right).`
             : `${r.summary}. The shot list is below.`);
  } finally { A.busy = false; b.classList.remove("down"); b.disabled = false; drawUse(); }
}

document.addEventListener("change", e => {
  const t = e.target;
  if (!A.c) return;
  if (t.dataset.angle) A.c.roles[t.dataset.angle] = t.value;
  else if (t.id === "a-mic-Host" || t.id === "a-mic-Guest") { A.c.mics[t.id.slice(6)] = t.value; drawMics(); }
  else if (t.id === "a-layout") {
    A.layout = t.value;
    const lay = t.value ? A.data.layouts[t.value] : A.data.choices;
    // a layout's roles only apply to angles of the same name
    const roles = Object.assign({}, A.c.roles);
    for (const [k, v] of Object.entries(lay.roles || {})) if (k in roles) roles[k] = v;
    A.c = Object.assign(JSON.parse(JSON.stringify(A.c)), JSON.parse(JSON.stringify(lay)), {roles});
    drawAngles();
  }
});
document.addEventListener("input", e => {
  const k = e.target.dataset && e.target.dataset.pace;
  if (!k || !A.c) return;
  A.c[k] = Number(e.target.value);
  if (k === "cutaway_min") A.c.cutaway_max = A.c.cutaway_min + 2;
  const p = PACE.find(x => x[0] === k);
  $("a-num-" + k).textContent = p[6](A.c[k]);
});
document.addEventListener("click", async e => {
  if (!A.c) return;
  const k = e.target.closest("[data-mode],[data-cover],[data-opt]");
  if (k && $("angles").contains(k)) {
    if (k.dataset.mode) A.c.mode = k.dataset.mode;
    else if (k.dataset.cover) A.c.cover = Object.assign({}, A.c.cover, {[k.dataset.cover]: !(A.c.cover || {})[k.dataset.cover]});
    else A.c[k.dataset.opt] = !A.c[k.dataset.opt];
    drawKeys();
  }
});
$("a-preview").addEventListener("click", () => aRun(false));
$("a-use").addEventListener("click", () => aRun(true));
$("a-off").addEventListener("click", async e => {
  if (A.busy || nothingYet(e.currentTarget)) return;
  const r = await api(`/api/angles/${encodeURIComponent(A.name)}/use`, {off: true});
  if (r.error) return aSay("⚠ " + r.error);
  A.data.use = false; A.data.choice = false; drawUse();
  aSay("Left out: Export makes the filler cut only for this interview.");
});
$("a-savelayout").addEventListener("click", async e => {
  if (nothingYet(e.currentTarget)) return;
  tap(e.currentTarget);
  const name = (window.prompt("Name this layout (for example the show's name):", A.layout || "") || "").trim();
  if (!name) return;
  const r = await api("/api/layouts", {name, choices: A.c});
  if (r.error) { aSay("⚠ " + r.error); return; }
  A.data.layouts = r.layouts; A.layout = name; drawAngles();
  aSay(`Saved the layout “${name}”.`);
});

anglesStart();

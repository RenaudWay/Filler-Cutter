// Start screen: pick a folder, answer the mic question, pick the speakers, START.
"use strict";
document.getElementById("topbar").innerHTML = TOP;
// page keys next to the Claude toggle; Export on the right
const PAGES = pageKeys("interviews", true);  // Review shows only once the chosen interview has one
document.querySelector(".row1").insertAdjacentHTML("beforeend",
  `<span class="spacer"></span><button class="key" id="export" title="Make the Final Cut file for the interview in the box below: the filler cut, the angle switching, or both">Export</button>`);
const $ = id => document.getElementById(id);
const sel = {folder: "", mic: null, host: "", guest: ""};
let S = null, check = null, runCheck = null, focus = null, warnOverride = null, toggle = null, first = true;
const held = {};  // key -> time its press ends (Show details, Try again: HOLD_MS)
const isHeld = k => (held[k] || 0) > Date.now();
function hold(k) { held[k] = Date.now() + HOLD_MS; render(); setTimeout(render, HOLD_MS + 20); }
const checks = {};  // folder -> check (for the display while running)

function lights(step, state) {
  // step: current step (1-7). state: "run" | "done" | "stopped" | "idle"
  let h = "";
  for (let i = 1; i <= 7; i++) {
    const c = state === "done" ? "done" : state === "idle" ? "" :
      i < step ? "done" : (i === step ? (state === "run" ? "now" : "") : "");
    h += `<i class="${c}"></i>`;
  }
  $("d-lights").innerHTML = h;
}

function warn(w) { warnOverride = w; render(); }

function showWarn(w) {
  const box = $("warn");
  if (!w || (!w.text && !(w.keys || []).length)) { box.hidden = true; return; }
  box.hidden = false;
  $("warn-text").textContent = w.text || "";
  const keys = $("warn-keys");
  const sig = (w.keys || []).map(k => k[0]).join("|") + "@" + (w.text || "");
  if (keys.dataset.sig === sig) { keys._w = w; heldTop(); return; }  // same keys: don't redraw under the mouse
  keys.dataset.sig = sig; keys._w = w;
  keys.innerHTML = "";
  (w.keys || []).forEach(([label], i) => {
    const b = document.createElement("button");
    b.className = "key small" + (holds(label) ? " light" : ""); b.textContent = label;
    b.addEventListener("click", async () => {
      if (holds(label)) { hold("warn|" + label); await keys._w.keys[i][1](); return; }
      b.classList.add("down");
      try { await keys._w.keys[i][1](); } finally { b.classList.remove("down"); }
    });
    keys.appendChild(b);
  });
  heldTop();
}

function heldTop() {
  $("warn-keys").querySelectorAll(".key").forEach(b => {
    if (holds(b.textContent)) b.classList.toggle("down", isHeld("warn|" + b.textContent));
  });
}

function slotOf(name) { return S && S.slots.find(s => s && s.name === name); }

async function showLog(name) {
  const box = $("log");
  if (!box.hidden && box.dataset.name === name) { box.hidden = true; return; }
  const r = await api("/api/log/" + encodeURIComponent(name));
  box.textContent = r.log || r.error || "";
  box.dataset.name = name; box.hidden = false;
}

async function retry(name) {
  $("log").hidden = true;
  const r = await api("/api/retry", {name});
  if (r.problem === "claude" || r.problem === "claude_setup") {
    return warn({display: claudeTrouble(r), text: r.error, keys: [["Continue", async () => {
      await api("/api/claude", {on: false}); toggle.set(false); warnOverride = null; await retry(name); }]]});
  }
  if (r.error) return warn({display: r._status === 409 ? "⚠ ONE AT A TIME" : "⚠ CAN'T TRY AGAIN", text: r.error});
  focus = name; warnOverride = null; await refresh();
}

function render() {
  if (!S) return;
  const p = S.progress || {};
  let name = "—", tl = null, au = null, step = 0, msg = "PICK AN INTERVIEW FOLDER", state = "idle", w = null;
  let blinkAudio = false;
  const fslot = focus && slotOf(focus);
  if (p.running) {
    const c = checks[p.name];
    name = p.name; step = p.step; msg = p.message || ""; state = "run";
    if (c) { tl = c.timeline_s; au = c.audio_s; }
  } else if (fslot && fslot.status !== "1/7") {
    const c = checks[fslot.name];
    name = fslot.name; step = fslot.step || 0;
    if (c) { tl = c.timeline_s; au = c.audio_s; }
    if (fslot.status === "REVIEW" || fslot.status.startsWith("CUT")) {
      state = "done"; step = 7; msg = fslot.message || "REVIEW READY";
      w = {text: "The review is ready. Click its slot, or Review at the top, to open it.", keys: []};
    } else if (fslot.status === "ERROR" || fslot.status === "WAIT") {
      state = "stopped"; msg = fslot.message || "⚠ A STEP FAILED";
      const keys = fslot.status === "ERROR"
        ? [["Show details", () => showLog(fslot.name)], ["Try again", () => retry(fslot.name)]]
        : [["Try again", () => retry(fslot.name)]];
      w = {text: fslot.problem || "", keys};
    }
  } else if (sel.folder && check) {
    name = sel.folder; tl = check.timeline_s; au = check.audio_s;
    const pr = (check.problems || [])[0];
    if (pr) {
      msg = pr.display; blinkAudio = pr.kind === "audio_long";
      w = {text: pr.message, keys: pr.key === "trim" ? [["Trim", trim]] : []};
    } else if (!sel.mic) msg = "MIXED MIC OR TWO MICS?";
    else if (sel.mic === "two" && !sel.guest) msg = "CHOOSE THE GUEST";
    else msg = toggle && !toggle.on ? "READY · CLAUDE OFF · PRESS START" : "READY · PRESS START";
  }
  if (warnOverride) { w = warnOverride; if (warnOverride.display) msg = warnOverride.display; }
  $("d-name").textContent = name.trim() ? name.toUpperCase() : (name ? "“" + name + "”" : "—");
  $("d-name").title = name;
  $("d-tl").textContent = clock(tl);
  $("d-au").textContent = clock(au);
  $("d-au").classList.toggle("blink", blinkAudio);
  $("d-step").textContent = `${step}/7`;
  $("d-msg").textContent = msg;
  lights(step, state);
  { const n = p.running ? null : boxName(), s = n && slotOf(n);
    PAGES.set(n, !!(s && (s.status === "REVIEW" || s.status.startsWith("CUT")))); }
  showWarn(w);
  renderStart();
  renderSlots();
}

function renderStart() {
  const p = S.progress || {}, b = $("start");
  document.querySelectorAll("[data-mic]").forEach(k => k.classList.toggle("down", k.dataset.mic === sel.mic));
  const ready = sel.folder && sel.mic && sel.host && (sel.mic !== "two" || sel.guest)
    && check && !(check.problems || []).length;
  b.classList.toggle("down", !!p.running || !!b.dataset.pressing);
  b.disabled = !!p.running || !!b.dataset.pressing || !ready;
  b.title = p.running ? "One interview at a time: " + p.name + " is running" : "";
}

function when(iso) {
  if (!iso) return "";
  const d = new Date(iso), now = new Date();
  const t = d.toLocaleTimeString("en-GB", {hour: "2-digit", minute: "2-digit"});
  return d.toDateString() === now.toDateString() ? "Today " + t
    : d.toLocaleDateString("en-GB", {day: "numeric", month: "short"});
}

function renderSlots() {
  const p = S.progress || {};
  const html = S.slots.map((s, i) => {
    if (!s) return `<div class="slot empty"><span class="snum">${i + 1}</span><div class="nm">Empty</div></div>`;
    const running = p.running && p.name === s.name;
    const open = s.status === "REVIEW" || s.status.startsWith("CUT");
    const line = [s.people, running ? "running" : when(s.worked)].filter(Boolean).join(" · ");
    const k = act => `key small${isHeld("slot|" + s.name + "|" + act) ? " down" : ""}`;
    const acts = s.status === "ERROR" ? `<span class="acts"><button class="${k("log")}" data-act="log">Show details</button><button class="${k("retry")}" data-act="retry">Try again</button></span>`
      : s.status === "WAIT" ? `<span class="acts"><button class="${k("retry")}" data-act="retry">Try again</button></span>`
      : s.status.startsWith("CUT") ? `<span class="acts"><button class="${k("angles")}" data-act="angles" title="Angle switching for this interview">Angles</button></span>` : "";
    return `<div class="slot${running ? " on" : ""}${open || running || acts ? "" : " idle"}" data-name="${esc(s.name)}" title="${open ? "Open the review" : ""}">
      <span class="snum">${s.number}</span>
      <div class="nm"><b>${esc(s.name)}</b><div class="muted">${esc(line)}</div></div>
      ${acts}<span class="stat${s.status === "WAIT" ? " blink" : ""}">${esc(s.status)}</span></div>`;
  }).join("");
  if ($("slots")._h !== html) { $("slots").innerHTML = html; $("slots")._h = html; }
}

function fillPickers() {
  // only redraw when something changed, so an open picker isn't closed by a poll
  const fc = folderChoices(S.folders, S.slots);
  const sig = JSON.stringify([fc, S.speakers, sel.folder, sel.host, sel.guest]);
  if (fillPickers.sig === sig) return;
  fillPickers.sig = sig;
  const f = $("folder"), keep = sel.folder;
  if (keep && !fc.fresh.includes(keep) && !fc.again.includes(keep)) fc.fresh.unshift(keep);
  const opts = names => names.map(n => `<option value="${esc(n)}">${esc(n)}</option>`).join("");
  const group = (label, names) => names.length ? `<optgroup label="${label}">${opts(names)}</optgroup>` : "";
  f.innerHTML = `<option value="">${fc.fresh.length || fc.again.length ? "Choose…" : "No new folders"}</option>` +
    group("New", fc.fresh) + group("Run again", fc.again);
  f.value = keep;
  // a name taken from a WAV that isn't a saved speaker yet: offer it too (it's saved when you press Start)
  const lower = S.speakers.map(n => n.toLowerCase());
  const fromWav = [sel.host, sel.guest].filter(n => n && !lower.includes(n.toLowerCase()));
  const sp = [...S.speakers, ...fromWav.filter((n, i) => fromWav.indexOf(n) === i)];
  for (const id of ["host", "guest"]) {
    const el = $(id), cur = sel[id];
    el.innerHTML = (id === "guest" ? `<option value="__none">None (one person)</option>` : "") +
      (sp.length ? "" : `<option value="">Add a speaker with +</option>`) +
      sp.map(n => `<option value="${esc(n)}">${esc(n)}</option>`).join("");
    el.value = cur === null ? "__none" : cur;
    if (el.value === "" && el.options.length && id === "host") { el.selectedIndex = 0; sel.host = el.value; }
    if (id === "guest" && el.value === "") {
      // first saved speaker who isn't the Host, else None
      const other = sp.find(n => n !== sel.host);
      el.value = other || "__none";
      sel.guest = other || null;
    }
  }
}

async function runCheckFor(name, mic) {
  const c = await api("/api/check", {folder: name, mic});
  if (!c.error) checks[name] = c;
  return c;
}

async function refresh() {
  const st = await api("/api/state");
  if (st.error) {
    S = S || {slots: [null, null, null, null], folders: [], speakers: [], progress: {}};
    warnOverride = {display: "⚠ APP NOT RUNNING", text: st.error};
    render(); return;
  }
  if (warnOverride && warnOverride.display === "⚠ APP NOT RUNNING") warnOverride = null;
  const wasRunning = S && S.progress && S.progress.running;
  S = st;
  if (first) {
    first = false;
    themeSwitch(S.theme);
    toggle = claudeToggle(S.claude_on, warn);
    const last = S.last || {};
    sel.host = last.host || S.speakers[0] || "";
    sel.guest = last.guest === null ? null : (last.guest || "");
    if (S.progress.running) focus = S.progress.name;
    // back from the review or angles page: show that interview in the box, ready to Export
    const back = new URLSearchParams(location.search).get("name");
    if (back && !focus && slotOf(back)) focus = back;
  }
  if (S.progress.running && !checks[S.progress.name]) {
    const s = slotOf(S.progress.name);
    runCheckFor(S.progress.name, s ? s.mic : null);
  }
  if (wasRunning && !S.progress.running) {
    focus = S.progress.name;
    if (sel.folder === focus) { sel.folder = ""; sel.mic = null; check = null; }
  }
  fillPickers();
  render();
}

async function loop() {
  await refresh();
  setTimeout(loop, S && S.progress && S.progress.running ? 1000 : 5000);
}

async function trim() {
  const r = await api("/api/trim", {folder: sel.folder, mic: sel.mic});
  if (r.error) return warn({display: "⚠ TRIM FAILED", text: r.error});
  check = r.check; checks[sel.folder] = r.check;
  warnOverride = r.made.length ? {text: "Made " + r.made.join(" and ") + ". Your exports are unchanged."} : null;
  render();
  if (warnOverride) setTimeout(() => { warnOverride = null; render(); }, 6000);
}

async function recheck() {
  check = null; render();
  if (!sel.folder) return;
  const want = [sel.folder, sel.mic];
  const c = await runCheckFor(sel.folder, sel.mic);
  if (sel.folder !== want[0] || sel.mic !== want[1]) return;  // a later choice has its own check
  if (c.error) return warn({display: "⚠ FOLDER", text: c.error});
  check = c;
  // two mics: the Host and Guest are the names the WAVs were exported with ("… - All Host.wav" -> Host)
  if (c.host_name && c.guest_name) { sel.host = c.host_name; sel.guest = c.guest_name; fillPickers(); }
  render();
}

$("folder").addEventListener("change", e => {
  sel.folder = e.target.value; sel.mic = null; focus = null; warnOverride = null;
  $("log").hidden = true; recheck();
});
document.querySelectorAll("[data-mic]").forEach(k => k.addEventListener("click", () => {
  sel.mic = k.dataset.mic; focus = null; warnOverride = null; recheck();
}));
$("host").addEventListener("change", e => { sel.host = e.target.value; render(); });
$("guest").addEventListener("change", e => { sel.guest = e.target.value === "__none" ? null : e.target.value; render(); });
$("reveal").addEventListener("click", () => api("/api/reveal", {}));

$("add").addEventListener("click", e => { tap(e.currentTarget); $("newsp").hidden = !$("newsp").hidden; $("sp-name").focus(); });
$("sp-cancel").addEventListener("click", e => { tap(e.currentTarget); $("newsp").hidden = true; });
$("sp-save").addEventListener("click", async e => {
  tap(e.currentTarget);
  const name = $("sp-name").value.trim(), note = $("sp-note").value.trim();
  if (!name) { $("sp-msg").textContent = "Type a name first."; return; }
  const r = await api("/api/speaker", {name, note});
  if (!r.ok) { $("sp-msg").textContent = r.error || "Couldn't save."; return; }
  S.speakers = r.speakers; sel.guest = name;
  $("sp-name").value = ""; $("sp-note").value = ""; $("newsp").hidden = true;
  $("sp-msg").textContent = "Starts at 2 silent frames, likely ums on.";
  fillPickers(); render();
});

$("start").addEventListener("click", async () => {
  const b = $("start");
  b.dataset.pressing = "1"; render();
  try {
    if (toggle.on) {
      $("d-msg").textContent = "CHECKING CLAUDE…";
      const r = await api("/api/claude", {on: true});
      if (!r.ok) {
        warn({display: claudeTrouble(r), text: r.message || r.error,
              keys: [["Continue", async () => { await api("/api/claude", {on: false}); toggle.set(false); warnOverride = null; await go(); }]]});
        return;
      }
    }
    await go();
  } finally { delete b.dataset.pressing; render(); }
});

async function go() {
  const folder = sel.folder;
  const r = await api("/api/start", {folder, mic: sel.mic, host: sel.host, guest: sel.guest});
  if (r.error) return warn({display: r._status === 409 ? "⚠ ONE AT A TIME" : "⚠ CAN'T START", text: r.error});
  focus = folder; warnOverride = r.moved ? {text: `“${r.moved}” was moved to To delete to free a slot.`} : null;
  if (r.moved) setTimeout(() => { warnOverride = null; render(); }, 8000);
  await refresh();
}

document.addEventListener("click", e => {
  const slot = e.target.closest(".slot[data-name]");
  if (!slot) return;
  const name = slot.dataset.name, s = slotOf(name);
  const act = e.target.closest("[data-act]");
  if (act && act.dataset.act === "angles") { location.href = "/angles?name=" + encodeURIComponent(name); return; }
  if (act) { hold("slot|" + name + "|" + act.dataset.act); act.dataset.act === "log" ? showLog(name) : retry(name); return; }
  if (s.status === "REVIEW" || s.status.startsWith("CUT")) { location.href = "/review/" + encodeURIComponent(name); return; }
  focus = name; warnOverride = null; render();
});

loop();

// ---- the one Export (16 Dec): the filler cut, the angle switching, or both together ----
function boxName() {
  const fslot = focus && slotOf(focus);
  return fslot ? fslot.name : (sel.folder || null);
}

async function exportOne(x) {
  const what = x.filler && x.angles ? "the filler cut with angle switching" : x.filler ? "the filler cut" : "the angle switching";
  warn({display: "EXPORTING…", text: `Making ${what} for “${x.name}”… (angles read both mics, so this can take a minute)`});
  const b = $("export"); b.classList.add("down"); b.disabled = true;
  try {
    const r = await api("/api/export/" + encodeURIComponent(x.name), {});
    if (r.error) return warn({display: "⚠ EXPORT FAILED", text: r.error});
    const file = r.file.split("/").pop();
    const extra = r.what === "filler" ? ` ${r.cuts} cuts, ${r.markers} markers.`
      : r.what === "both" ? ` ${r.cuts} cuts, ${r.markers} markers; ${r.summary}.` : ` ${r.summary}.`;
    warn({display: "EXPORTED", text: `Made “${file}” in Filler Cutter Files › ${x.name}.${extra} A Finder window shows it. In Final Cut: File › Import › XML…`,
          keys: [["Show in Finder", () => api("/api/reveal", {name: x.name, file})]]});
    api("/api/reveal", {name: x.name, file});  // 16 Dec (Wayne): a Finder window pops open at the new file
    await refresh();
  } finally { b.classList.remove("down"); b.disabled = false; }
}

$("export").addEventListener("click", async e => {
  tap(e.currentTarget);
  if (S && S.progress && S.progress.running)
    return warn({display: "⚠ ONE AT A TIME", text: `Wait for “${S.progress.name}” to finish, then press Export.`});
  const r = await api("/api/exports");
  if (r.error) return warn({display: "⚠ EXPORT", text: r.error});
  const list = r.exports || [], hit = list.find(x => x.name === boxName());
  if (hit) return exportOne(hit);
  if (!list.length) return warn({display: "⚠ NOTHING TO EXPORT", text: "Finish a review, or press Use in export on the Angle switching page, then Export."});
  if (list.length === 1) return exportOne(list[0]);
  warn({display: "EXPORT WHICH INTERVIEW?", text: "Choose the interview to export:",
        keys: list.map(x => [x.name, () => exportOne(x)])});
});

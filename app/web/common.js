// Shared by both screens: talking to the app, the top panel, the Claude toggle.
"use strict";
const TOKEN = document.querySelector('meta[name="fc-token"]').content;

async function api(path, body) {
  const opt = body === undefined ? {} : {
    method: "POST", headers: {"Content-Type": "application/json", "X-FC-Token": TOKEN},
    body: JSON.stringify(body)};
  let r;
  try { r = await fetch(path, opt); }
  catch (e) { return {error: "The Filler Cutter app isn't running. Open it from the Dock, then reload this page.", _down: true, _status: 0}; }
  let j;
  try { j = await r.json(); } catch (e) { j = {error: "The app gave no answer (" + r.status + ")."}; }
  j._status = r.status;
  return j;
}

const esc = t => String(t == null ? "" : t).replace(/[&<>"']/g,
  c => ({"&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;"})[c]);

function clock(s) {
  if (s == null || isNaN(s)) return "--:--";
  s = Math.round(s);
  const h = Math.floor(s / 3600), m = Math.floor(s % 3600 / 60), x = String(s % 60).padStart(2, "0");
  return h ? `${h}:${String(m).padStart(2, "0")}:${x}` : `${m}:${x}`;
}

// a key that presses down for a moment when clicked
function tap(el) { el.classList.add("down"); setTimeout(() => el.classList.remove("down"), 140); }

// Light ▬ Dark switch. The page opens in the saved look (the server puts the class on <html>).
function themeSwitch(theme) {
  const sw = document.getElementById("theme"), cap = sw.querySelector(".cap");
  const show = t => {
    cap.style.left = t === "dark" ? "calc(100% - 22px)" : "4px";
    sw.querySelectorAll(".swt").forEach(s => s.classList.toggle("on", s.dataset.t === t));
    sw.dataset.t = t;
    sw.title = t === "dark" ? "Dark" : "Light";
    document.documentElement.className = t;
  };
  show(theme === "light" || !theme ? "light" : "dark");
  sw.addEventListener("click", async e => {
    const s = e.target.closest(".swt");
    const t = s ? s.dataset.t : (sw.dataset.t === "light" ? "dark" : "light");
    show(t);
    await api("/api/theme", {theme: t});
  });
}

// What the black display says when Claude can't be used (16 Dec: a clear message when
// Claude Code isn't installed or signed in on this Mac, e.g. the MacBook; it stays until OK).
function claudeTrouble(r) {
  return r.problem === "claude_setup" ? "⚠ CLAUDE CODE ISN'T SET UP ON THIS MAC" : "⚠ CLAUDE ISN'T REACHABLE";
}

// Claude toggle: up with an orange light = Claude helps; down = Claude off.
function claudeToggle(on, warn) {
  const k = document.getElementById("claude");
  const show = v => { k.classList.toggle("down", !v); k.dataset.on = v ? "1" : "";
    k.title = v ? "Claude helps: false starts, word check, who speaks (mixed mic)" : "Claude is off"; };
  show(on);
  k.addEventListener("click", async () => {
    if (k.dataset.busy) return;
    if (k.dataset.on) { show(false); await api("/api/claude", {on: false}); return; }
    k.dataset.busy = "1"; k.classList.remove("down");
    const r = await api("/api/claude", {on: true});
    delete k.dataset.busy;
    if (r.ok) show(true);
    else { show(false); warn && warn({display: claudeTrouble(r), text: r.message || r.error,
      keys: [[r.problem === "claude_setup" ? "OK" : "Continue", () => warn(null)]]}); }
  });
  return {get on() { return !!k.dataset.on; }, set: show};
}

const TOP = `
  <div class="top">
    <div class="brand">RenaudWay · Filler Cutter</div>
    <div class="sw" id="theme"><span class="swt" data-t="light">Light</span><div class="track"><div class="cap"></div></div><span class="swt" data-t="dark">Dark</span></div>
  </div>
  <div class="row1"><button class="key toggle" id="claude"><span class="led"></span>Claude toggle</button></div>`;

// The Export key (16 Dec), also on the angles and review pages: exports this page's interview,
// the filler cut, the angle switching, or both together. name(): the interview; tell(text): show a message;
// ready(): an error to show instead (e.g. unsaved choices), or null.
function exportKey(name, tell, ready) {
  const row = document.querySelector(".row1");
  if (!row.querySelector(".spacer")) row.insertAdjacentHTML("beforeend", `<span class="spacer"></span>`);
  row.querySelector(".spacer").insertAdjacentHTML("afterend",
    `<button class="key" id="export" title="Make the Final Cut file for this interview: the filler cut, the angle switching, or both">Export</button>`);
  const b = document.getElementById("export");
  b.addEventListener("click", async () => {
    if (b.disabled) return;
    const n = name();
    if (!n) return tell("Choose an interview first.");
    const stop = ready && ready();
    if (stop) return tell(stop);
    b.classList.add("down"); b.disabled = true;
    tell(`Exporting “${n}”… (angles read both mics, so this can take a minute)`);
    try {
      const r = await api("/api/export/" + encodeURIComponent(n), {});
      if (r.error) return tell("⚠ " + r.error);
      const file = r.file.split("/").pop();
      const pz = r.pauses ? `, ${r.pauses} long pause${r.pauses === 1 ? "" : "s"} trimmed` : "";  // 1.2
      const extra = r.what === "filler" ? ` ${r.cuts} cuts, ${r.markers} markers${pz}.`
        : r.what === "both" ? ` ${r.cuts} cuts, ${r.markers} markers${pz}; ${r.summary}.` : ` ${r.summary}.`;
      tell(`Exported “${file}” to Filler Cutter Files › ${n}.${extra} A Finder window shows it. In Final Cut: File › Import › XML…`);
      api("/api/reveal", {name: n, file});  // 16 Dec (Wayne): a Finder window pops open at the new file
    } finally { b.classList.remove("down"); b.disabled = false; }
  });
}

// The page keys (16 Dec), the same on every page, next to the Claude toggle:
// Home, Review, Long pauses, Angle switching (1.2, 27 Dec: Wayne's order from 12 Dec),
// leaving out the page you're on. set(name, reviewReady) points them at one interview;
// Review and Long pauses open their blank page when that interview has no review ready.
function pageKeys(here, hideReview) {  // hideReview: no longer used (1.1: Review always shows)
  const pages = [["interviews", "Home", "Back to your interviews", "/"],
                 ["review", "Review", "Review this interview's fillers", "/review"],
                 ["pauses", "Long pauses", "Trim this interview's long pauses", "/pauses"],
                 ["angles", "Angle switching", "Cut a multicam to whoever is speaking", "/angles"]];
  document.getElementById("claude").insertAdjacentHTML("afterend", pages.filter(p => p[0] !== here)
    .map(([id, label, title, href]) => `<a class="key" id="go-${id}" href="${href}" title="${title}">${label}</a>`).join(""));
  const k = id => document.getElementById("go-" + id);
  ["review", "pauses"].forEach(id => {
    if (k(id)) k(id).addEventListener("click", e => {
      if (k(id).classList.contains("off")) return e.preventDefault();
      // 1.2: a page with unsaved changes asks before you leave it
      if (window.pageLeave && !window.pageLeave()) e.preventDefault();
    });
  });
  ["interviews", "angles"].forEach(id => {
    if (k(id)) k(id).addEventListener("click", e => { if (window.pageLeave && !window.pageLeave()) e.preventDefault(); });
  });
  return {
    set(name, reviewReady) {
      const q = name ? "?name=" + encodeURIComponent(name) : "";
      if (k("interviews")) k("interviews").href = "/" + q;
      if (k("angles")) k("angles").href = "/angles" + q;
      // 1.1 (17 Dec): Review always opens; with no review ready it shows the blank page (1.2: Long pauses too)
      const ok = !!(name && reviewReady);
      [["review", "Review", "The Review page (no review ready yet)"],
       ["pauses", "Long pauses", "The Long pauses page (no review ready yet)"]].forEach(([id, what, none]) => {
        if (!k(id)) return;
        k(id).href = ok ? `/${id}/` + encodeURIComponent(name) : `/${id}`;
        k(id).classList.remove("off");
        k(id).hidden = false;
        k(id).title = ok ? `${what}: “${name}”` : none;
      });
    }
  };
}

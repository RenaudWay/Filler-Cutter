"""The review page: a slider for the clear-break setting, with sound clips.

Writes a folder holding index.html and clips/. For every filler you can play
the original moment and, where there are pauses both sides, the same moment as
it will sound after the cut. Drag the slider to see which fillers each setting
cuts and which it leaves in with a marker. Everything stays on this Mac.
"""
import html
import json
import wave
from array import array
from pathlib import Path

from . import clearance as C
from . import falsestarts as FS
from . import detect as D
from .refine import read_pcm
from .roles import ROLES

CLIP_RATE = 32000
PAD = 0.8  # seconds of context before each clip
AFTER = 1.6  # seconds played after a cut, so the next words are heard


def _write_wav(path, samples, rate=CLIP_RATE):
    with wave.open(str(path), "wb") as w:
        w.setnchannels(1)
        w.setsampwidth(2)
        w.setframerate(rate)
        w.writeframes(samples.tobytes())


def build(fillers_path, out_dir, fps, tc_start=0, drop_frame=False, audio=None,
          min_clear=3, speaker=None, title=None, likely=True, settings=None, names=None):
    """settings: who -> (min_clear, likely); names: who -> saved speaker name.
    Without them, one slider for `speaker` at min_clear / likely."""
    rows, groups, title = build_rows(fillers_path, out_dir, fps, tc_start, drop_frame, audio,
                                     min_clear, speaker, title, likely, settings, names)
    page = Path(out_dir) / "index.html"
    page.write_text(_html(rows, groups, title, fps))
    return page, rows


def build_rows(fillers_path, out_dir, fps, tc_start=0, drop_frame=False, audio=None,
               min_clear=3, speaker=None, title=None, likely=True, settings=None, names=None):
    """The review rows and slider groups, writing the sound clips to out_dir/clips.
    Returns (rows, groups, title). Used by the page above and by the app."""
    if settings is None:
        settings = lambda who: (min_clear, likely)  # noqa: E731
        names = {None: speaker}
    data = json.loads(Path(fillers_path).read_text())
    media = audio or data.get("media")
    if not media or not Path(media).exists():
        raise SystemExit("The review page needs the timeline WAV: pass --audio Project.wav")
    samples, rate = read_pcm(media, rate=CLIP_RATE)
    aud = C.Audio(samples, rate)
    from .cli import _shift, _words
    shift = _shift(fillers_path, aud)
    words = _words(fillers_path)
    out = Path(out_dir)
    clips = out / "clips"
    clips.mkdir(parents=True, exist_ok=True)
    n = len(samples)

    def seg(a, b):
        return samples[max(0, int(a * rate)): min(n, int(b * rate))]

    rows = []
    for f in data["fillers"]:
        if f.get("keep"):
            continue
        if f.get("type") == "false_start":
            rows.append(_false_start_row(f, aud, fps, shift, words, seg, clips,
                                         tc_start, drop_frame))
            continue
        m = C.measure(f, aud, fps, shift, words)
        check = bool(f.get("possible_miss"))
        if m["sound"]:
            lo, hi = m["sound"]
        else:
            lo, hi = float(f["start"]) - shift, float(f["end"]) - shift
        w0, w1 = max(0.0, lo - PAD), hi + PAD
        name = f"{f['index'] + 1:03d}"
        _write_wav(clips / f"{name}.wav", seg(w0, w1))
        cut_file = cut_len = forced_len = None
        edges = C.cut_edges(m, fps)
        if edges:
            a, b = edges
            if b > a:
                cut_len = round(float(b - a), 3)
                w0, w1 = min(w0, a - 0.3), max(w1, b + AFTER)
                joined = seg(w0, a) + seg(b, w1)
                _write_wav(clips / f"{name} cut.wav", joined)
                cut_file = f"clips/{name} cut.wav"
                # re-export the original over the same window so both play the same context
                _write_wav(clips / f"{name}.wav", seg(w0, w1))
        # what "Cut anyway" would sound like (for rows left in with a marker)
        fa, fb = C.forced_edges(m, samples, rate, fps, shift, audio=aud, words=words)
        forced_file = None
        if fb > fa:
            forced_len = round(float(fb - fa), 3)
            v0, v1 = max(0.0, min(lo, fa) - PAD), max(hi, fb) + AFTER
            _write_wav(clips / f"{name} forced.wav", seg(v0, fa) + seg(fb, v1))
            forced_file = f"clips/{name} forced.wav"
            if not cut_file:
                _write_wav(clips / f"{name}.wav", seg(v0, v1))
        rows.append({
            "n": f["index"] + 1,
            "tc": D.timecode(lo if m["sound"] else float(f["start"]), fps, tc_start, drop_frame),
            "word": "(sound, no word)" if check else f["text"].strip(",.?"),
            "check": check,
            "before": m["clear_before"],
            "after": m["clear_after"],
            "clear": m["clear"],
            "clash": m.get("clash"),
            "hiss": C.too_hissy(m),
            "dur": round(m["sound"][1] - m["sound"][0], 2) if m["sound"] else None,
            "found": bool(m["sound"]),
            "orig": f"clips/{name}.wav",
            "cut": cut_file,
            "forced": forced_file,
            "force": f.get("force"),  # True: Wayne cuts it; False: Wayne keeps it; None: automatic
            "context": f.get("context", ""),
            "cut_len": cut_len,        # seconds removed by the cut / by a hand cut (for the app's display)
            "forced_len": forced_len,
        })
    for r, f in zip(rows, [f for f in data["fillers"] if not f.get("keep")]):
        r["who"] = f.get("who")
        r["who_unsure"] = bool(f.get("who_unsure"))
    people = sorted({r["who"] for r in rows}, key=lambda w: ROLES.index(w) if w in ROLES else 9)
    groups = []
    for who in people or [None]:
        mc, lk = settings(who)
        name = (names or {}).get(who)
        groups.append({"key": who or "", "label": who or name or "this speaker",
                       "saved": name if who and name and name != who else None,
                       "n": mc, "likely": bool(lk)})
    return rows, groups, title or Path(media).stem


def _false_start_row(f, aud, fps, shift, words, seg, clips, tc_start, drop_frame):
    m = FS.measure(f, aud, fps, shift, words)
    lo, hi = FS.span(m, shift)
    w0, w1 = max(0.0, lo - 1.0), hi + 1.2
    name = f"{f['index'] + 1:03d}"
    cut_file = cut_len = forced_len = None
    if m["cut"]:
        a, b = m["cut"]
        cut_len = round(float(b - a), 3)
        w0, w1 = min(w0, a - 0.6), max(w1, b + 1.2)
        _write_wav(clips / f"{name} cut.wav", seg(w0, a) + seg(b, w1))
        cut_file = f"clips/{name} cut.wav"
    forced_file = None
    if not m["cut"]:
        fc = FS.forced_cut(f, aud, fps, shift)
        if fc:
            a, b = fc
            forced_len = round(float(b - a), 3)
            w0, w1 = min(w0, a - 0.6), max(w1, b + AFTER)
            _write_wav(clips / f"{name} forced.wav", seg(w0, a) + seg(b, w1))
            forced_file = f"clips/{name} forced.wav"
    _write_wav(clips / f"{name}.wav", seg(w0, w1))
    return {
        "n": f["index"] + 1,
        "tc": D.timecode(lo, fps, tc_start, drop_frame),
        "word": f["text"].strip(",.?"),
        "fs": True,
        "foreign": f.get("kind") == "foreign",
        "restart": f["restart_text"].strip(",.?"),
        "approved": bool(f.get("approved")),
        "problem": m["problem"],
        "why": f.get("why", ""),
        "found": True, "check": False, "clear": 99, "before": 0, "after": 0, "clash": None,
        "dur": round(hi - lo, 2),
        "orig": f"clips/{name}.wav",
        "cut": cut_file,
        "forced": forced_file,
        "force": f.get("force"),
        "context": f.get("context", ""),
        "cut_len": cut_len,
        "forced_len": forced_len,
    }


def _html(rows, groups, title, fps):
    t = html.escape(title)
    roles = any(g["key"] for g in groups)
    data = json.dumps(rows).replace("</", "<\\/")
    gdata = json.dumps(groups).replace("</", "<\\/")
    sliders = "".join(f"""
  <div class="slider">
    <label title="Frames of quiet a filler needs before and after it to be cut{" (saved as " + html.escape(g["saved"]) + ")" if g["saved"] else ""}. Fillers below this stay in, with a to-do marker."><span>{html.escape(g["label"])}: Silent frames</span><span class="val" data-v="{k}"></span></label>
    <input class="s" data-g="{k}" type="range" min="0" max="25" step="1" value="{g["n"]:g}">
    <label class="switch"><input type="checkbox" class="lk" data-g="{k}" {"checked" if g["likely"] else ""}>
      Cut likely ums <small>(short sounds with no word, standing alone, up to {C.MAX_LIKELY_UM:g} s)</small></label>
  </div>""" for k, g in enumerate(groups))
    return f"""<!doctype html>
<html lang="en"><head><meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<title>Filler review: {t}</title>
<script>(function(){{var t="light";try{{t=localStorage.getItem("fillerReviewTheme")==="system"?"system":"light"}}catch(e){{}}
document.documentElement.dataset.theme=t}})();</script>
<style>
:root {{ --paper:#F8F5F2; --ink:#2E2723; --mocha:#8F6E5D; --tan:#D7C0A3; --gold:#B8975A;
        --muted:#7a6d66; --cut:#5f7a5a; --host:#7a4f8a; --guest:#3f6a8a; --forced:#8F6E5D; --mark:#a66a3f; --check:#4f6f8f; --fs:#3d6fb0; --row:#fff; }}
@media (prefers-color-scheme: dark) {{
  html[data-theme=system] {{ --paper:#1d1917; --ink:#efe8e2; --muted:#a99c93; --row:#272220; --tan:#5a4a3f; }} }}
header {{ position:relative }}
.theme {{ position:absolute; top:20px; right:34px; width:110px; user-select:none }}
.theme .lbls {{ position:relative; height:16px; margin-bottom:4px; font-size:10px; letter-spacing:.16em;
               text-transform:uppercase; color:var(--muted) }}
.theme .lbls span {{ position:absolute; top:0; transform:translateX(-50%); cursor:pointer; white-space:nowrap }}
.theme .lbls span[data-t="0"] {{ left:13px }} .theme .lbls span[data-t="1"] {{ left:97px }}
.theme .lbls span.on {{ color:var(--ink) }}
.theme input[type=range] {{ -webkit-appearance:none; appearance:none; width:110px; height:28px;
                           margin:0; background:transparent; cursor:pointer }}
.theme {{ --track:#e6e3df; --track-edge:#c8c3bd }}
@media (prefers-color-scheme: dark) {{ html[data-theme=system] .theme {{ --track:#4a4440; --track-edge:#5e5650 }} }}
.theme input[type=range]::-webkit-slider-runnable-track {{ height:8px; border-radius:4px; background:var(--track);
    border:1px solid var(--track-edge) }}
.theme input[type=range]::-moz-range-track {{ height:8px; border-radius:4px; background:var(--track);
    border:1px solid var(--track-edge) }}
.theme input[type=range]::-webkit-slider-thumb {{ -webkit-appearance:none; width:26px; height:26px;
    margin-top:-10px; border-radius:50%; border:none;
    background:radial-gradient(circle at 42% 35%, #b9b7b4 0%, #9a9895 55%, #7f7d7a 100%);
    box-shadow:0 3px 5px rgba(0,0,0,.45), inset 0 1px 1px rgba(255,255,255,.45) }}
.theme input[type=range]::-moz-range-thumb {{ width:26px; height:26px; border-radius:50%; border:none;
    background:radial-gradient(circle at 42% 35%, #b9b7b4 0%, #9a9895 55%, #7f7d7a 100%);
    box-shadow:0 3px 5px rgba(0,0,0,.45) }}
.theme .ticks {{ display:flex; justify-content:space-between; padding:0 12.5px; margin-top:-2px }}
.theme .ticks i {{ width:1px; height:5px; background:var(--muted) }}
* {{ box-sizing:border-box }}
body {{ margin:0; background:var(--paper); color:var(--ink);
       font:15px/1.45 "Avenir Next", Avenir, -apple-system, sans-serif; }}
header {{ padding:28px 24px 8px; max-width:1100px; margin:auto }}
h1 {{ font:400 30px/1.1 Didot, "Bodoni 72", Georgia, serif; margin:0 0 4px }}
.sub {{ color:var(--muted) }}
.panel {{ position:sticky; top:0; z-index:2; background:var(--paper);
         border-bottom:1px solid var(--gold); }}
.panel-in {{ max-width:1100px; margin:auto; padding:14px 24px; display:flex;
            flex-wrap:wrap; gap:14px 28px; align-items:center }}
.slider {{ flex:1 1 320px }}
.slider label {{ display:flex; justify-content:space-between; font-weight:600 }}
input[type=range] {{ width:100%; accent-color:var(--mocha) }}
.val {{ display:inline-block; min-width:46px; padding:1px 8px; text-align:center;
        border:1.5px solid var(--ink); border-radius:6px;
        font:600 20px/1.3 "SF Mono", Menlo, monospace; color:var(--ink) }}
.slider label {{ align-items:center }}
.counts span {{ display:inline-block; margin-right:16px }}
.counts b {{ font-size:20px }}
.pill {{ padding:2px 9px; border-radius:20px; font-size:12px; font-weight:600; color:#fff;
         white-space:nowrap }}
.p-likely {{ background:var(--cut); outline:2px dashed var(--cut); outline-offset:1px }}
.whobtn {{ font:inherit; font-size:12px; font-weight:600; border:1px solid var(--tan);
         background:var(--row); color:var(--ink); border-radius:6px; padding:2px 8px; cursor:pointer }}
.whobtn.Host {{ background:var(--host); border-color:var(--host); color:#fff }}
.whobtn.Guest {{ background:var(--guest); border-color:var(--guest); color:#fff }}
.p-forced {{ background:var(--forced) }}
.fcbtn {{ display:none; margin-top:6px; font:inherit; font-size:14px; font-weight:600;
         padding:6px 14px; border-radius:8px; border:2px solid var(--forced);
         background:transparent; color:var(--ink); cursor:pointer; min-height:34px }}
tr.can-cut .fcbtn {{ display:inline-block }}
.p-dk {{ background:#b0503f; margin-right:4px }}
.p-chosen {{ background:var(--forced); margin-left:4px }} .p-kept {{ background:var(--muted); margin-left:4px }}
.fcbtn.on {{ background:var(--forced); color:#fff }}
.whobtn.changed {{ border-color:var(--mocha); outline:2px solid var(--mocha) }}
.whobtn.unsure {{ border-style:dashed }}
.switch {{ display:flex; gap:8px; align-items:center; font-weight:600; cursor:pointer }}
.switch input {{ width:18px; height:18px; accent-color:var(--mocha) }}
.switch small {{ font-weight:400; color:var(--muted) }}
.clash {{ font-size:12px; color:var(--mark); margin-top:3px }}
.p-fs {{ background:var(--cut) }} .p-label {{ background:var(--fs) }}
.fsbox {{ display:flex; gap:6px; align-items:center; font-size:12px; margin-top:4px; cursor:pointer }}
.fsbox input {{ accent-color:var(--mocha) }}
.why {{ font-size:12px; color:var(--muted); margin-top:3px }}
.p-cut {{ background:var(--cut) }} .p-mark {{ background:var(--mark) }} .p-check {{ background:var(--check) }}
.filters button, .tell {{ font:inherit; border:1px solid var(--tan); background:transparent;
         color:var(--ink); border-radius:20px; padding:4px 12px; cursor:pointer }}
.filters button.on {{ background:var(--mocha); color:#fff; border-color:var(--mocha) }}
.tell {{ border-color:var(--mocha) }}
main {{ max-width:1100px; margin:auto; padding:12px 24px 60px }}
table {{ width:100%; border-collapse:collapse }}
th {{ text-align:left; font-size:12px; text-transform:uppercase; letter-spacing:.06em;
      color:var(--muted); padding:8px 6px; border-bottom:1px solid var(--tan) }}
td {{ padding:8px 6px; border-bottom:1px solid color-mix(in srgb, var(--tan) 45%, transparent);
      vertical-align:middle }}
tr.hidden {{ display:none }}
td.num, td.fr {{ font-variant-numeric:tabular-nums; color:var(--muted) }}
td.word {{ font-weight:600 }}
td.ctx {{ color:var(--muted); font-size:13px }}
.ctx b {{ color:var(--ink) }}
.play {{ font:inherit; font-size:13px; border:1px solid var(--tan); background:var(--row);
         color:var(--ink); border-radius:6px; padding:3px 9px; cursor:pointer; white-space:nowrap }}
.play .ico {{ margin-right:7px }}
.play:disabled {{ opacity:.35; cursor:default }}
.play.on {{ background:var(--mocha); color:#fff; border-color:var(--mocha) }}
.bar {{ display:inline-flex; gap:2px; vertical-align:middle }}
.bar i {{ display:block; width:5px; height:12px; background:var(--tan); border-radius:1px }}
.bar i.q {{ background:var(--cut) }}
.note {{ color:var(--muted); font-size:13px; margin-top:24px }}
@media (max-width:700px) {{ td.ctx, th.ctx {{ display:none }} }}
</style></head><body>
<header>
  <h1>Filler review: {t}</h1>
  <div class="theme" title="Page colours: light, or follow the Mac (light or dark)">
    <div class="lbls"><span data-t="0">Light</span><span data-t="1">System</span></div>
    <input id="theme" type="range" min="0" max="1" step="1" value="0" aria-label="Page colours">
    <div class="ticks"><i></i><i></i></div>
  </div>
</header>
<div class="panel"><div class="panel-in">
{sliders}
  <div class="counts">
    <span><b id="nc">0</b> <span class="pill p-cut">Auto cut</span></span>
    <span><b id="nk">0</b> <span class="pill p-likely">Likely um</span></span>
    <span><b id="nm">0</b> <span class="pill p-mark">Marker</span></span>
    <span><b id="nl">0</b> <span class="pill p-check">Listen</span></span>
    <span><b id="nx">0</b> <span class="pill p-forced">Cut</span></span>
    <span><b id="nf">0</b> <span class="pill p-fs">False start cut</span></span>
    <span><b id="nb">0</b> <span class="pill p-label">Labelled</span></span>
  </div>
  <div class="filters" id="filters">
    <button data-f="all" class="on">All</button>
    <button data-f="cut">Auto cut</button>
    <button data-f="likely">Likely um</button>
    <button data-f="mark">Marker</button>
    <button data-f="check">Listen</button>
    <button data-f="chosen">Cut</button>
    <button data-f="fsall">False starts</button>
    <button data-f="foreign">Not English</button>
  </div>
  <button class="tell" id="tell" title="Copies a line to paste to Claude">Copy setting for Claude</button>
</div></div>
<main>
<table><thead><tr><th>#</th><th>Timecode</th>{"<th>Who</th>" if roles else ""}<th>Word</th><th>Quiet before / after</th>
<th>Result</th><th>Hear it</th><th class="ctx">Context</th></tr></thead><tbody id="rows"></tbody></table>
<p class="note">{"<b>Who</b>: Host or Guest, from the transcript or the louder mic (a dashed button means the mics were close). Click it to switch if it's wrong; the switch is in the line you copy for Claude. " if roles else ""}Quiet is measured in frames at {fps:g} fps. A dash means no clear sound was found
for the filler (it runs straight into the speech), so it's never cut, whatever the setting.
"Overlaps" means the sound found also covers a word Whisper is sure of, so it might be a real
word: it's never cut either.
<b>Auto cut</b> rows are cut by the tool on its own. <b>Cut</b> buttons: on a Marker or Listen row, press it to cut that filler even without a clean break (play "If cut" first). The row stays in its list and also shows under <b>Cut</b>. On an Auto cut or Likely um row the button starts ticked: press it to keep that filler in (it moves to Marker or Listen, marked "Not cut"). Rows marked "never cut" use Whisper's own times when cut by hand, so listen carefully. <b>Listen</b> rows are sound with no word: Whisper may have missed or misheard an um there.
With <b>Cut likely ums</b> on, the short ones standing alone between clear breaks are cut as
<b>Likely um</b>; play them to make sure none is a breath or a real word. Tell Claude any numbers
to keep, or any other Listen rows that are ums. <b>Not English</b> rows are stretches in Danish (chat that isn't part of the podcast). They start ticked to cut, from just before the Danish to just before the English restarts; untick any you want to keep. <b>False starts</b> are phrases the speaker
abandons and restarts, picked by Claude from the transcript. Tick the ones to cut: the cut keeps
the breath before the phrase and ends just before the restart word. Unticked ones arrive in
Final Cut Pro with a blue marker and a labelled clip (switched off) over the phrase. The "after cut" clip is exactly what the cut command will do: the join lands
in the middle of each pause.</p>
</main>
<audio id="player"></audio>
<script>
(function() {{
  const names = ["light", "system"], r = document.getElementById("theme");
  const show = () => document.querySelectorAll(".theme .lbls span").forEach(
    s => s.classList.toggle("on", +s.dataset.t === +r.value));
  r.value = Math.max(0, names.indexOf(document.documentElement.dataset.theme));
  const set = v => {{ r.value = v; const t = names[+v]; document.documentElement.dataset.theme = t;
    try {{ localStorage.setItem("fillerReviewTheme", t); }} catch (e) {{}} show(); }};
  r.addEventListener("input", () => set(r.value));
  document.querySelectorAll(".theme .lbls span").forEach(s => s.addEventListener("click", () => set(s.dataset.t)));
  show();
}})();
const ROWS = {data};
const GROUPS = {gdata}, ROLES = {"true" if roles else "false"};
const sl = [...document.querySelectorAll(".s")], lks = [...document.querySelectorAll(".lk")];
const gi = r => Math.max(0, GROUPS.findIndex(g => g.key === (r.who || "")));
const tb = document.getElementById("rows"), player = document.getElementById("player");
let filter = "all", playing = null;
const esc = t => t.replace(/[&<>]/g, c => ({{"&":"&amp;","<":"&lt;",">":"&gt;"}})[c]);
function bar(fr) {{
  const n = Math.min(10, Math.round(fr));
  let h = ""; for (let i = 0; i < 10; i++) h += `<i class="${{i < n ? "q" : ""}}"></i>`;
  return `<span class="bar" title="${{fr}} frames">${{h}}</span>`;
}}
function base(r) {{
  // what the tool does on its own at the current settings
  const k = gi(r), N = +sl[k].value, lk = lks[k];
  if (r.fs) return (fsOn(r) && (r.cut || r.forced)) ? "fs" : "label";
  const ok = r.found && r.cut && !r.clash && !r.hiss && r.clear >= N;
  return r.check ? ((lk.checked && ok && r.dur <= {C.MAX_LIKELY_UM}) ? "likely" : "check")
                 : (ok ? "cut" : "mark");
}}
const isAuto = st => st === "cut" || st === "likely";
const fsOn = r => !!(r.approved || r.force === true);
function status(r) {{
  // the list a row sits in: an auto cut you switched off moves to Marker / Listen
  const st = base(r);
  if (isAuto(st) && r.force === false) return r.check ? "check" : "mark";
  return st;
}}
function willCut(r) {{
  const b = base(r);
  return isAuto(b) ? r.force !== false : (r.force === true && !!r.forced && !r.fs);
}}
const chosen = r => !r.fs && r.force === true && !!r.forced && !isAuto(base(r));
const kept = r => !r.fs && r.force === false && isAuto(base(r));
function render() {{
  sl.forEach((x, k) => {{ const N = +x.value;
    document.querySelector(`[data-v="${{k}}"]`).textContent = N; }});
  let c = {{cut:0, likely:0, mark:0, check:0, chosen:0, fs:0, label:0}};
  tb.querySelectorAll("tr").forEach(tr => {{
    const r = ROWS[+tr.dataset.i], st = status(r); c[st]++;
    if (chosen(r)) c.chosen++;
    const pill = tr.querySelector(".pill");
    pill.className = "pill p-" + st;
    pill.textContent = r.foreign ? (st === "fs" ? "Danish cut" : (r.cut ? "Danish kept" : "Danish: no clean cut"))
      : {{cut:"Auto cut", likely:"Likely um", mark:"Marker", check:"Listen",
          fs:"False start cut", label:"Labelled"}}[st];
    const extra = tr.querySelector(".pill2");
    extra.className = "pill pill2 " + (chosen(r) ? "p-chosen" : kept(r) ? "p-kept" : "");
    extra.textContent = chosen(r) ? "Cut" : kept(r) ? "Not cut" : "";
    extra.style.display = (chosen(r) || kept(r)) ? "" : "none";
    if (r.fs) {{
      const src = r.cut || r.forced;
      tr.classList.toggle("can-cut", !!src);
      const fb = tr.querySelector(".fcbtn"), on = fsOn(r);
      fb.classList.toggle("on", on); fb.innerHTML = on ? "&#10003; Cut" : "Cut";
      const after = tr.querySelectorAll(".play")[1];
      after.dataset.src = src || ""; after.disabled = !src;
      after.innerHTML = on ? "<span class='ico'>&#9654;</span>After cut" : "<span class='ico'>&#9654;</span>If cut";
    }}
    if (!r.fs) {{
      const auto = isAuto(base(r)), cuts = willCut(r);
      const src = auto ? r.cut : r.forced;
      tr.classList.toggle("can-cut", !!src);
      const fb = tr.querySelector(".fcbtn");
      fb.classList.toggle("on", cuts); fb.innerHTML = cuts ? "&#10003; Cut" : "Cut";
      const after = tr.querySelectorAll(".play")[1];
      after.dataset.src = src || ""; after.disabled = !src;
      after.innerHTML = cuts ? "<span class='ico'>&#9654;</span>After cut" : "<span class='ico'>&#9654;</span>If cut";
    }}
    const fsRow = st === "fs" || st === "label";
    const show = filter === "all" || filter === st || (filter === "chosen" && chosen(r))
                 || (filter === "fsall" && fsRow && !r.foreign) || (filter === "foreign" && r.foreign);
    tr.classList.toggle("hidden", !show);
  }});
  document.getElementById("nc").textContent = c.cut;
  document.getElementById("nk").textContent = c.likely;
  document.getElementById("nm").textContent = c.mark;
  document.getElementById("nl").textContent = c.check;
  document.getElementById("nx").textContent = c.chosen;
  document.getElementById("nf").textContent = c.fs;
  document.getElementById("nb").textContent = c.label;
}}
tb.innerHTML = ROWS.map((r, i) => `<tr data-i="${{i}}">
  <td class="num">${{r.n}}</td><td class="num">${{r.tc}}</td>
  ${{ROLES ? `<td><button class="whobtn ${{r.who || ""}}${{r.who_unsure ? " unsure" : ""}}" title="Click to switch Host / Guest">${{r.who || "?"}}</button></td>` : ""}}
  <td class="word">${{r.fs ? `${{r.foreign ? `<span class="pill p-dk">Not English</span> ` : ""}}&ldquo;${{esc(r.word)}}&rdquo; &rarr; ${{esc(r.restart)}}` : esc(r.word)}}</td>
  <td class="fr">${{r.fs ? (r.cut ? `<button class="fcbtn" type="button">Cut</button>`
      : `<div class="clash">can't cut cleanly: ${{esc(r.problem || "")}}</div><button class="fcbtn" type="button">Cut</button>`) + `<div class="why">${{esc(r.why)}}</div>` : `${{r.found ? `${{bar(r.before)}} ${{r.before}} / ${{r.after}} ${{bar(r.after)}}` : "&ndash;"}}
    <button class="fcbtn" type="button">Cut</button>
    ${{r.clash ? `<div class="clash">overlaps &ldquo;${{esc(r.clash)}}&rdquo;: never cut</div>` : ""}}
    ${{r.hiss && !r.clash ? `<div class="clash">hissy consonant in the sound: may be a word, never cut</div>` : ""}}`}}</td>
  <td><span class="pill"></span><span class="pill pill2"></span></td>
  <td><button class="play" data-src="${{r.orig}}"><span class='ico'>&#9654;</span>Original</button>
      <button class="play" data-src="${{r.cut || ""}}" ${{r.cut ? "" : "disabled"}}><span class='ico'>&#9654;</span>After cut</button></td>
  <td class="ctx">${{esc(r.context).replace(/\\[(.*?)\\]/, "<b>[$1]</b>")}}</td></tr>`).join("");
tb.addEventListener("change", e => {{
  if (!e.target.classList.contains("ok")) return;
  ROWS[+e.target.closest("tr").dataset.i].approved = e.target.checked; render();
}});
tb.addEventListener("click", e => {{
  const fb = e.target.closest(".fcbtn");
  if (fb) {{
    const r = ROWS[+fb.closest("tr").dataset.i], auto = !r.fs && isAuto(base(r));
    if (r.fs) {{ const on = fsOn(r); r.approved = !on; r.force = null; }}
    else if (willCut(r)) r.force = auto ? false : null;
    else r.force = auto ? null : true;
    render(); return;
  }}
  const w = e.target.closest(".whobtn");
  if (w) {{
    const r = ROWS[+w.closest("tr").dataset.i];
    if (r.was === undefined) r.was = r.who;
    r.who = r.who === "Host" ? "Guest" : "Host";
    w.textContent = r.who; w.classList.toggle("changed", r.who !== r.was);
    w.classList.toggle("Host", r.who === "Host"); w.classList.toggle("Guest", r.who === "Guest");
    render(); return;
  }}
  const b = e.target.closest(".play"); if (!b || b.disabled) return;
  if (playing === b) {{ player.pause(); b.classList.remove("on"); playing = null; return; }}
  if (playing) playing.classList.remove("on");
  player.src = encodeURI(b.dataset.src); player.play(); b.classList.add("on"); playing = b;
}});
player.addEventListener("ended", () => {{ if (playing) playing.classList.remove("on"); playing = null; }});
document.getElementById("filters").addEventListener("click", e => {{
  const b = e.target.closest("button"); if (!b) return;
  filter = b.dataset.f;
  document.querySelectorAll("#filters button").forEach(x => x.classList.toggle("on", x === b));
  render();
}});
document.getElementById("tell").addEventListener("click", async e => {{
  const fsCut = ROWS.filter(r => r.fs && !r.foreign && fsOn(r) && (r.cut || r.forced)).map(r => r.n);
  const dkOn = ROWS.filter(r => r.foreign && fsOn(r) && (r.cut || r.forced)).map(r => r.n);
  const dkOff = ROWS.filter(r => r.foreign && !fsOn(r)).map(r => r.n);
  const sets = GROUPS.map((g, k) => `${{sl[k].value}} frames for ${{g.label}}${{g.saved ? ` (${{g.saved}})` : ""}}, `
    + `likely ums ${{lks[k].checked ? "on" : "off"}}`).join("; ");
  const moved = ROWS.filter(r => r.was !== undefined && r.who !== r.was).map(r => `${{r.n}}=${{r.who}}`);
  const cutOn = ROWS.filter(chosen).map(r => r.n), keptOn = ROWS.filter(kept).map(r => r.n);
  const line = `Filler cutter: use ${{sets}}; false starts to cut: ${{fsCut.length ? fsCut.join(", ") : "none"}}`
    + (dkOn.length || dkOff.length ? `; Danish to cut: ${{dkOn.length ? dkOn.join(", ") : "none"}}`
       + (dkOff.length ? ` (keep ${{dkOff.join(", ")}})` : "") : "")
    + `; cut: ${{cutOn.length ? cutOn.join(", ") : "none"}}`
    + `; don't cut: ${{keptOn.length ? keptOn.join(", ") : "none"}}`
    + (moved.length ? `; who changes: ${{moved.join(" ")}}` : "") + ".";
  try {{ await navigator.clipboard.writeText(line); e.target.textContent = "Copied"; }}
  catch (_) {{ prompt("Copy this line to Claude:", line); }}
  setTimeout(() => e.target.textContent = "Copy setting for Claude", 1500);
}});
sl.forEach(x => x.addEventListener("input", render));
lks.forEach(x => x.addEventListener("change", render));
render();
</script></body></html>"""

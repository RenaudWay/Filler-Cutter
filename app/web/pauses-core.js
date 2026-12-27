/* Long pauses: which pauses are listed and how much each loses.
   Same rule as fillercut/pausecut/core.py (listed / trim_for), so the review
   page can move the faders without asking the server. Tested against Python
   in tests/test_pausecut.py. */
(function (root) {
  const MARGIN = 0.08, MIN_CUT_FRAMES = 2;
  const PRESETS = { natural: { over: 2.0, keep: 1.0 }, tighter: { over: 1.2, keep: 0.5 } };
  const frames = (sec, fps) => Math.floor(sec * fps + 0.5 - 1e-9);  // same as core.frames
  const r6 = v => Math.round(v * 1e6) / 1e6, r3 = v => Math.round(v * 1e3) / 1e3;

  function trimFor(c, keep, frame) {
    const pe = c.start, ns = c.end;
    const [s0, s1] = c.silent || [pe, ns];
    const outside = (s0 - pe) + (ns - s1);
    const r = Math.max(keep - outside, 2 * MARGIN);
    const a = s0 + r / 2, b = s1 - r / 2;
    const fa = Math.ceil(a / frame - 1e-9) * frame, fb = Math.floor(b / frame + 1e-9) * frame;
    if (fb - fa < MIN_CUT_FRAMES * frame - 1e-9) return null;
    return [r6(fa), r6(fb), r3((ns - pe) - (fb - fa))];
  }

  function listed(candidates, s, choices) {
    const keep = s.keep_frames / s.fps, frame = 1 / s.fps, out = [];
    choices = choices || {};
    for (const c of candidates) {
      if (c.len <= s.over + 1e-9) continue;
      if (c.between && s.between === false) continue;
      const t = trimFor(c, keep, frame);
      if (!t) continue;
      out.push(Object.assign({}, c, { cut: [t[0], t[1]], result: t[2], choice: choices[c.id] || "trim" }));
    }
    out.forEach((r, i) => { r.n = i + 1; });
    return out;
  }

  function presetName(s) {
    for (const [k, p] of Object.entries(PRESETS))
      if (Math.abs(s.over - p.over) < 1e-6 && s.keep_frames === frames(p.keep, s.fps)) return k;
    return "custom";
  }

  function applyPreset(s, name) {
    const p = PRESETS[name];
    return p ? Object.assign({}, s, { preset: name, over: p.over, keep_frames: frames(p.keep, s.fps) })
             : Object.assign({}, s, { preset: "custom" });
  }

  const api = { MARGIN, PRESETS, frames, trimFor, listed, presetName, applyPreset };
  if (typeof module === "object" && module.exports) module.exports = api;
  else root.PausesCore = api;
})(this);

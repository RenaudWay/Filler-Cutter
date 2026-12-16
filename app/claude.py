"""Claude Code in the background, for the app's three jobs (turns, word check,
false starts).

Uses the copy of Claude Code inside the Claude desktop app (no install). It was
signed in once by Wayne in Terminal (28 Nov). Checked 28 Nov with 2.1.331: these
flags work in print mode and keep it locked down:
  --safe-mode               no skills, hooks, CLAUDE.md or MCP servers (cheaper, nothing else runs)
  --strict-mcp-config       no MCP servers
  --no-session-persistence  nothing saved to the session list
  --tools Read,Write        the only tools it has: no shell, no web
  --permission-mode acceptEdits --permission-prompts none
                            writes inside its working folder (the interview's
                            report folder) are allowed; anything else is denied
Claude reads only text the app prepared from the transcript. No audio is sent.
"""
import json
import re
import subprocess
import tempfile
import time
from pathlib import Path
from string import Template

DEFAULT_BASE = Path.home() / "Library" / "Application Support" / "Claude" / "claude-code"
FLAGS = ["--output-format", "json", "--safe-mode", "--strict-mcp-config",
         "--no-session-persistence", "--tools", "Read,Write",
         "--permission-mode", "acceptEdits", "--permission-prompts", "none"]
JOBS = {"turns": "turns.json", "wordcheck": "wordcheck.json", "falsestarts": "picks.json"}
TRANSCRIPT = "claude-transcript.txt"
ROWS = "claude-wordcheck-rows.txt"
PROMPTS = Path(__file__).resolve().parent / "prompts"
ROLES = ("Host", "Guest")


def _version(p: Path, base: Path):
    try:
        return tuple(int(x) for x in p.relative_to(base).parts[0].split("."))
    except ValueError:
        return None


# a command-line install of Claude Code, used when the desktop app's copy isn't there (e.g. the MacBook)
FALLBACKS = (Path.home() / ".local" / "bin" / "claude", Path("/opt/homebrew/bin/claude"),
             Path("/usr/local/bin/claude"))


def find_claude(base: Path = DEFAULT_BASE, fallbacks=FALLBACKS):
    """The newest claude binary inside the desktop app's folder, else a command-line install, else None."""
    base = Path(base)
    if base.is_dir():
        found = [(v, p) for p in base.glob("*/*/claude.app/Contents/MacOS/claude")
                 if p.is_file() and (v := _version(p, base)) is not None]
        if found:
            return max(found)[1]
    return next((Path(p) for p in fallbacks if Path(p).is_file()), None)


_SIGNED_OUT = re.compile(r"/login|not logged in|log in|invalid api key|authenticat", re.I)


def signed_out(text) -> bool:
    """Claude Code's answer says it needs signing in."""
    return bool(_SIGNED_OUT.search(text or ""))


def _run(claude, prompt, cwd, timeout):
    """Run one print-mode call. Returns (ok, text, seconds)."""
    t0 = time.monotonic()
    try:
        r = subprocess.run([str(claude), "-p", prompt, *FLAGS], cwd=str(cwd),
                           stdin=subprocess.DEVNULL, capture_output=True, text=True,
                           timeout=timeout)
    except subprocess.TimeoutExpired:
        return False, f"timed out after {timeout} s", time.monotonic() - t0
    except OSError as e:
        return False, f"couldn't start Claude Code: {e}", time.monotonic() - t0
    dt = time.monotonic() - t0
    try:
        out = json.loads(r.stdout)
    except ValueError:
        return False, (r.stdout + r.stderr).strip()[-500:] or f"exit code {r.returncode}", dt
    text = str(out.get("result", ""))
    return (r.returncode == 0 and not out.get("is_error")), text, dt


def ping(claude, timeout=60):
    """A tiny test call: True if Claude Code answers (signed in and working),
    "setup" if it says it needs signing in, else False."""
    if not claude or not Path(claude).is_file():
        return False
    with tempfile.TemporaryDirectory(prefix="filler-cutter-ping-") as d:
        ok, text, _ = _run(claude, "Reply with the word ready", d, timeout)
    if ok and "ready" in text.lower():
        return True
    return "setup" if signed_out(text) else False


# ---- what Claude reads -------------------------------------------------------

def _mmss(t):
    return f"{int(t // 60):02d}:{int(t % 60):02d}"


def write_transcript(report_dir: Path) -> Path:
    """words.json as numbered text: '[mm:ss] Host: 0:When 1:I ...'."""
    words = json.loads((report_dir / "words.json").read_text())["words"]
    lines, cur, who = [], [], None
    for i, w in enumerate(words):
        if cur and (w.get("who") != who or len(cur) >= 20):
            lines.append(cur)
            cur = []
        if not cur:
            who = w.get("who")
            cur.append(f"[{_mmss(w['start'])}]" + (f" {who}:" if who else ""))
        cur.append(f"{i}:{w['text'].strip()}")
    if cur:
        lines.append(cur)
    out = report_dir / TRANSCRIPT
    out.write_text(f"{len(words)} words, numbered 0 to {len(words) - 1}.\n\n"
                   + "\n".join(" ".join(x) for x in lines) + "\n")
    return out


def wordcheck_rows(fillers_data: dict) -> list:
    """Row numbers (index + 1) of the ambiguous words Claude should decide."""
    return [f["index"] + 1 for f in fillers_data["fillers"]
            if f.get("needs_review") and not f.get("possible_miss")
            and f.get("type") != "false_start" and not f.get("keep")]


def write_rows(report_dir: Path) -> Path:
    data = json.loads((report_dir / "fillers.json").read_text())
    by = {f["index"] + 1: f for f in data["fillers"]}
    lines = []
    for n in wordcheck_rows(data):
        f = by[n]
        who = f" ({f['who']})" if f.get("who") else ""
        lines.append(f"{n}: \"{f['text'].strip()}\"{who} in: {f.get('context', '')}")
    out = report_dir / ROWS
    out.write_text(f"{len(lines)} rows to decide.\n\n" + "\n".join(lines) + "\n")
    return out


# ---- checking what Claude wrote ---------------------------------------------

def _int(x):
    return isinstance(x, int) and not isinstance(x, bool)


def check_turns(d, n_words):
    if not isinstance(d, dict) or not isinstance(d.get("turns"), list) or not d["turns"]:
        return 'expected {"turns": [{"from": 0, "who": "Host"}, ...]} with at least one turn'
    last = -1
    for t in d["turns"]:
        if not isinstance(t, dict) or not _int(t.get("from")) or t.get("who") not in ROLES:
            return f'each turn needs a word number "from" and "who" Host or Guest: {t!r}'
        if not 0 <= t["from"] < n_words:
            return f"turn word {t['from']} out of range (0 to {n_words - 1})"
        if t["from"] <= last:
            return "turns must be in order of their word numbers"
        last = t["from"]
    if d["turns"][0]["from"] != 0:
        return "the first turn must start at word 0"
    return None


def check_wordcheck(d, rows):
    rows = set(rows)
    if not isinstance(d, dict) or set(d) - {"cut", "keep"} or not set(d) & {"cut", "keep"}:
        return 'expected {"cut": [row numbers], "keep": [row numbers]}'
    seen = {}
    for k in ("cut", "keep"):
        v = d.get(k, [])
        if not isinstance(v, list) or not all(_int(x) for x in v):
            return f'"{k}" must be a list of row numbers'
        for x in v:
            if x not in rows:
                return f"row {x} out of range (rows to decide: {sorted(rows)})"
            if x in seen:
                return f"row {x} is in both cut and keep" if seen[x] != k else f"row {x} listed twice"
            seen[x] = k
    return None


def check_picks(d, n_words):
    if not isinstance(d, dict) or not isinstance(d.get("picks"), list):
        return 'expected {"picks": [{"from": i, "to": j, "restart": k, "why": "..."}]}'
    for p in d["picks"]:
        if not isinstance(p, dict) or not all(_int(p.get(k)) for k in ("from", "to", "restart")):
            return f'each pick needs word numbers "from", "to" and "restart": {p!r}'
        if not 0 <= p["from"] <= p["to"] < p["restart"]:
            return f"pick {p!r}: need from <= to < restart"
        if p["restart"] >= n_words:
            return f"pick word {p['restart']} out of range (0 to {n_words - 1})"
    return None


# ---- asking ------------------------------------------------------------------

def _prompt(job, report_dir):
    write_transcript(report_dir)
    if job == "wordcheck":
        write_rows(report_dir)
    text = (PROMPTS / f"{job}.md").read_text()
    return Template(text).substitute(transcript=TRANSCRIPT, rows=ROWS, out=JOBS[job])


def _set_aside(path: Path):
    """Move an earlier output out of the way (never delete it)."""
    if not path.exists():
        return
    n, dest = 1, path.with_name(f"{path.stem} (before retry).json")
    while dest.exists():
        n += 1
        dest = path.with_name(f"{path.stem} (before retry {n}).json")
    path.rename(dest)


def _log(log, line):
    with log.open("a") as fh:
        fh.write(time.strftime("%Y-%m-%d %H:%M:%S ") + line.rstrip() + "\n")


def ask(job, report_dir, claude, validate, timeout=900):
    """Run one job. Returns the JSON Claude wrote, or None after one retry."""
    report_dir = Path(report_dir)
    out = report_dir / JOBS[job]
    log = report_dir / f"claude-{job}.log"
    base = _prompt(job, report_dir)
    err = None
    for attempt in (1, 2):
        _set_aside(out)
        prompt = base if err is None else (
            base + f"\n\nYour last {out.name} was rejected: {err}. Write {out.name} again, fixing that.")
        ok, text, dt = _run(claude, prompt, report_dir, timeout)
        _log(log, f"try {attempt}: {dt:.1f} seconds, {'answered' if ok else 'failed'}: {text[:300]}")
        if not out.exists():
            err = text if not ok and text.startswith(("timed out", "couldn't start")) else f"no {out.name} was written"
        else:
            try:
                data = json.loads(out.read_text())
            except ValueError:
                err = f"{out.name} is not JSON"
            else:
                err = validate(data)
                if err is None:
                    _log(log, f"try {attempt}: {out.name} OK")
                    return data
        _log(log, f"try {attempt}: problem: {err}")
    _log(log, "gave up: carrying on without this job")
    return None


def reason(job, report_dir) -> str:
    """The last problem logged for a job, for the message on screen."""
    log = Path(report_dir) / f"claude-{job}.log"
    if not log.exists():
        return ""
    probs = re.findall(r"problem: (.*)", log.read_text())
    return probs[-1] if probs else ""

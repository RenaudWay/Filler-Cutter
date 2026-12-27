"""The 7 steps of a job, run in one background thread, one interview at a time.

Each step calls the tested command-line tool (`python -m fillercut ...`) as a
subprocess with a list argv, so results match the command line exactly. Steps
already done for the same settings are skipped (report/app-steps.json), so Try
again carries on where a job stopped."""
import json
import os
import re
import shutil
import subprocess
import threading
import time
from dataclasses import asdict, dataclass
from pathlib import Path

from . import claude as CL
from . import folders as F
from .tools import tool_path

SKILL_DIR = Path(__file__).resolve().parent.parent
# 16 Dec 2026: one generic folder on any Mac, made by the app: interviews + its own To delete
ROOT = Path.home() / "Movies" / "Filler Cutter Files"
TO_DELETE = ROOT / "To delete"
PY = os.environ.get("FILLERCUT_PY") or str(Path.home() / ".venvs" / "fillercut" / "bin" / "python")  # the Mac app sets its own
STEPS = ["Checked files", "Transcribed", "Aligned", "Host and Guest", "Finding fillers",
         "Claude: word check and false starts", "Review ready"]
BUSY = "One interview at a time: wait for the one running to finish."
STOPPED = ("The app stopped while this was running (the Mac slept or restarted, "
           "or the window was closed). Press Try again to carry on.")


def run_tool(argv, log, py=PY, cwd=SKILL_DIR):
    """Run `fillercut <argv>`; append the command and its output to `log`."""
    log = Path(log)
    log.parent.mkdir(parents=True, exist_ok=True)
    with log.open("a") as fh:
        fh.write(time.strftime("%Y-%m-%d %H:%M:%S ") + "fillercut " + " ".join(
            f'"{a}"' if " " in a else a for a in argv) + "\n")
    r = subprocess.run([py, "-m", "fillercut", *argv], cwd=str(cwd), capture_output=True,
                       text=True, stdin=subprocess.DEVNULL,
                       env=dict(os.environ, PATH=tool_path()))  # finds ffmpeg when started from the Dock
    with log.open("a") as fh:
        fh.write(r.stdout + r.stderr + f"(exit code {r.returncode})\n\n")
    return r.returncode, (r.stdout + r.stderr).strip()


@dataclass
class Job:
    folder: Path
    mic: str              # "mixed" or "two"
    host_as: str
    guest_as: str | None  # None: one person
    claude_on: bool

    @property
    def name(self):
        return Path(self.folder).name

    @property
    def people(self):
        return self.host_as + (f" + {self.guest_as}" if self.guest_as else "")


class StepFailed(Exception):
    def __init__(self, problem, log=None, status="ERROR"):
        super().__init__(problem)
        self.problem, self.log, self.status = problem, log, status


def _tail(text, n=4):
    lines = [x for x in text.strip().splitlines() if x.strip()]
    return "\n".join(lines[-n:])


class Runner:
    def __init__(self, store, tool=run_tool, claude_path=None, ask=CL.ask, build=None):
        self.store, self.tool, self.claude_path, self.ask = store, tool, claude_path, ask
        self.build = build
        self.lock = threading.Lock()
        self.thread = None
        self.progress = {"running": False, "name": "", "step": 0, "message": "", "problem": ""}
        # a job that was running when the app stopped can't be still running now
        for s in store.slots():
            if s and re.fullmatch(r"\d/7", s.status):
                store.update(s.name, status="ERROR", problem=STOPPED,
                             message="STOPPED")

    @property
    def busy(self):
        return self.progress["running"]

    def start(self, job: Job):
        with self.lock:
            if self.busy:
                return BUSY
            self.progress = {"running": True, "name": job.name, "step": 1,
                             "message": "CHECKING FILES…", "problem": "", "moved": None}
        try:
            slot, moved = self.store.start(job.name, job.people)
            self.progress["moved"] = moved
            self.store.update(job.name, mic=job.mic, host_as=job.host_as, guest_as=job.guest_as,
                              claude_on=job.claude_on, folder=str(job.folder), problem="", log="",
                              message="CHECKING FILES…", step=1, status="1/7")
        except Exception as e:
            self.progress["running"] = False
            return f"Couldn't start: {e}"
        self.thread = threading.Thread(target=self._run, args=(job,), daemon=True)
        self.thread.start()
        return None

    def resume(self, name, claude_on=None):
        """Try again with the same settings; claude_on: the Claude switch as it is now."""
        s = self.store.slot(name)
        if s is None:
            return f"No interview called {name}"
        folder = Path(s.folder) if s.folder else self.store.root / name
        on = s.claude_on if claude_on is None else bool(claude_on)
        return self.start(Job(folder, s.mic, s.host_as, s.guest_as, on))

    def wait(self, timeout=None):
        if self.thread:
            self.thread.join(timeout)

    # ---- running ----
    def _say(self, job, step, message):
        self.progress.update(step=step, message=message)
        self.store.update(job.name, step=step, status=f"{step}/7", message=message)

    def _tool(self, argv, log):
        code, out = self.tool([str(a) for a in argv], log)
        if code != 0:
            raise StepFailed(_tail(out) or f"exit code {code}", log)
        return out

    def _claude(self):
        return self.claude_path or CL.find_claude()

    def _run(self, job: Job):
        d = Path(job.folder)
        rep = d / "report"
        notes = {}  # step -> notes shown when the review is ready (kept in app-steps.json)
        try:
            rep.mkdir(exist_ok=True)
            # 1. checked files (always)
            self._say(job, 1, "CHECKING FILES…")
            check = F.check_folder(d, job.mic)
            if check.problems:
                p = check.problems[0]
                raise StepFailed(p.message, None, status="WAIT")
            self.store.update(job.name, project=str(check.project))
            self.check = check
            done = self._done(rep, job, check, notes)
            self._mark(rep, job, done, 1, notes)
            words, fillers = rep / "words.json", rep / "fillers.json"
            # 2. transcribed
            if 2 not in done:
                log = rep / "step 2.log"
                if job.mic == "two":
                    self._say(job, 2, "MIXING MICS…")
                    wav = self._free(d / f"{job.name} (mixed).wav")
                    self._tool(["mix", check.host_wav, check.guest_wav, "-o", wav], log)
                else:
                    wav = check.wavs[0]
                self._say(job, 2, "TRANSCRIBING…")
                self._tool(["transcribe", wav, "-o", words, "--language", "en"], log)
                self._mark(rep, job, done, 2, notes)
            # 3. aligned
            if 3 not in done:
                self._say(job, 3, "ALIGNING WORDS…")
                self._tool(["align", words], rep / "step 3.log")
                self._mark(rep, job, done, 3, notes)
            # 4. host and guest
            if 4 not in done:
                log = rep / "step 4.log"
                if job.guest_as is None:
                    self._say(job, 4, "ONE SPEAKER")
                    self._one_speaker(words)
                elif job.mic == "two":
                    self._say(job, 4, "HOST AND GUEST…")
                    self._tool(["roles", words, "--host", check.host_wav, "--guest", check.guest_wav], log)
                else:
                    turns = None
                    if job.claude_on:
                        self._say(job, 4, "CLAUDE: WHO SPEAKS…")
                        n = len(json.loads(words.read_text())["words"])
                        got = self.ask("turns", rep, self._claude(),
                                       lambda x: CL.check_turns(x, n))
                        if got is not None:
                            turns = rep / "turns.json"  # exactly what was checked
                            turns.write_text(json.dumps(got, indent=1))
                        else:
                            notes.setdefault(4, []).append("Claude didn't answer: everyone is Guest")
                    else:
                        self._say(job, 4, "CLAUDE OFF")
                    if turns is None:
                        turns = rep / "turns (Claude off).json"
                        turns.write_text(json.dumps({"turns": [{"from": 0, "who": "Guest"}]}))
                    self._tool(["roles", words, "--turns", turns], log)
                self._mark(rep, job, done, 4, notes)
            # 5. finding fillers
            if 5 not in done:
                log = rep / "step 5.log"
                self._say(job, 5, "FINDING FILLERS…")
                self._tool(["detect", words, "--fcpxml", check.project, "-o", fillers,
                            "--csv", rep / "fillers.csv"], log)
                self._tool(["held", fillers], log)
                self._tool(["foreign", fillers], log)
                self._mark(rep, job, done, 5, notes)
                self._pauses(d, check, rep / "step 5.log")
            # 6. Claude: word check and false starts
            if 6 not in done:
                log = rep / "step 6.log"
                if job.claude_on:
                    self._say(job, 6, "CLAUDE: WORD CHECK…")
                    data = json.loads(fillers.read_text())
                    rows = CL.wordcheck_rows(data)
                    if rows:
                        got = self.ask("wordcheck", rep, self._claude(),
                                       lambda x: CL.check_wordcheck(x, rows))
                        if got is None:
                            notes.setdefault(6, []).append("Claude didn't answer: word check skipped")
                        else:
                            self._apply_wordcheck(fillers, got)
                    self._say(job, 6, "CLAUDE: FALSE STARTS…")
                    n = len(json.loads(words.read_text())["words"])
                    got = self.ask("falsestarts", rep, self._claude(),
                                   lambda x: CL.check_picks(x, n))
                    if got is None:
                        notes.setdefault(6, []).append("Claude didn't answer: no false starts")
                    else:
                        (rep / "picks.json").write_text(json.dumps(got, indent=1))
                        self._tool(["false-starts", fillers, rep / "picks.json"], log)
                else:
                    self._say(job, 6, "CLAUDE OFF")
                    notes.setdefault(6, []).append("CLAUDE OFF: no word check or false starts")
                self._mark(rep, job, done, 6, notes)
            # 7. review ready
            self._say(job, 7, "BUILDING REVIEW…")
            build = self.build
            if build is None:
                from .review_data import build_review as build
            build(d, job.host_as, job.guest_as)
            self._mark(rep, job, done, 7, notes)
            msg = " · ".join(["REVIEW READY", *[n for k in sorted(notes) for n in notes[k]]])
            self.store.update(job.name, status="REVIEW", step=7, message=msg, problem="")
            self.progress.update(step=7, message=msg)
        except StepFailed as e:
            self.store.update(job.name, status=e.status, problem=e.problem,
                              log=str(e.log or ""), message="⚠ " + ("CHECK THE FOLDER" if e.status == "WAIT" else "A STEP FAILED"))
            self.progress.update(problem=e.problem)
        except Exception as e:  # never fail silently
            self.store.update(job.name, status="ERROR", problem=f"{type(e).__name__}: {e}",
                              message="⚠ A STEP FAILED")
            self.progress.update(problem=str(e))
        finally:
            self.progress["running"] = False

    # ---- helpers ----
    @staticmethod
    def _pauses(d, check, log):
        """1.2 (27 Dec): find the long pauses, so the Long pauses page opens ready.
        Never stops the run: if it fails, the page has a Find key."""
        try:
            from . import pauses as PZ
            wavs = [w for w in (check.host_wav, check.guest_wav) if w] or check.wavs[:1]
            PZ.find(d, [Path(w) for w in wavs])
        except Exception as e:
            with Path(log).open("a") as fh:
                fh.write(f"long pauses not found ({type(e).__name__}: {e}); use Find on the Long pauses page\n")

    # ---- helpers ----
    @staticmethod
    def _free(path: Path):
        n = 1
        p = path
        while p.exists():
            n += 1
            p = path.with_name(path.stem.replace("(mixed)", f"(mixed {n})") + path.suffix)
        return p

    @staticmethod
    def _settings(job):
        return {"mic": job.mic, "host_as": job.host_as, "guest_as": job.guest_as,
                "claude_on": job.claude_on}

    @staticmethod
    def _inputs(check):
        """What each step was made from: path, size and time of the WAV(s) and project."""
        def fp(p):
            p = Path(p)
            if p.is_dir():  # .fcpxmld bundle
                p = p / "Info.fcpxml"
            st = p.stat()
            return [str(p), st.st_size, st.st_mtime_ns]
        wavs = [w for w in (check.host_wav, check.guest_wav) if w] or check.wavs[:1]
        return {"wav": [fp(w) for w in wavs], "project": fp(check.project)}

    def _done(self, rep, job, check, notes):
        """Steps already done from the same files and settings (app-steps.json).
        A new WAV export redoes everything; a new project redoes step 5 on; new
        speakers or Claude switch redo step 4 on. Notes of kept steps come back."""
        f = rep / "app-steps.json"
        try:
            rec = json.loads(f.read_text())
        except (OSError, ValueError):
            return set()
        done = set(rec.get("done", []))
        old, ins = rec.get("job", {}), rec.get("inputs", {})
        now = self._inputs(check)
        if old.get("mic") != job.mic or ins.get("wav") != now["wav"]:
            return set()
        if old != self._settings(job):
            done = {s for s in done if s <= 3}  # the transcript doesn't depend on them
        if ins.get("project") != now["project"]:
            done = {s for s in done if s <= 4}
        done -= {1, 7}
        for k, v in rec.get("notes", {}).items():
            if int(k) in done:
                notes[int(k)] = list(v)
        return done

    def _mark(self, rep, job, done, step, notes):
        done.add(step)
        (rep / "app-steps.json").write_text(json.dumps(
            {"done": sorted(done), "job": self._settings(job), "inputs": self._inputs(self.check),
             "notes": {str(k): v for k, v in notes.items() if k in done}}, indent=1))

    @staticmethod
    def _one_speaker(words: Path):
        """One person: no Host/Guest labels left over from an earlier two-person run."""
        data = json.loads(words.read_text())
        if "roles" not in data and not any("who" in w for w in data["words"]):
            return
        shutil.copy2(words, words.with_name("words (before one speaker).json"))
        data.pop("roles", None)
        for w in data["words"]:
            w.pop("who", None)
            w.pop("who_by", None)
        words.write_text(json.dumps(data, indent=1))

    @staticmethod
    def _apply_wordcheck(fillers: Path, got):
        """Claude's word check, as SKILL.md step 3: cut -> needs_review false,
        keep -> keep true. Rows not listed stay as they are (never cut)."""
        data = json.loads(fillers.read_text())
        cut, keep = set(got.get("cut", [])), set(got.get("keep", []))
        for f in data["fillers"]:
            n = f["index"] + 1
            if n in cut:
                f["needs_review"] = False
            elif n in keep:
                f["keep"] = True
        shutil.copy2(fillers, fillers.with_name("fillers (before word check).json"))
        fillers.write_text(json.dumps(data, indent=1))

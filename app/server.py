"""Filler Cutter app server: http://127.0.0.1:4181 (this Mac only).

- Listens on 127.0.0.1 only, never the network.
- Every change (POST) needs this run's private token, which is written into the
  app's own pages, plus an Origin of this app; GETs check the Host too. So no
  other web page can drive it or read from it.
- Reads and writes only inside the interviews folder (Filler Cutter Files), the skill's speakers.json
  (through the `speaker` command) and Filler Cutter Files/To delete (moves only).
"""
import html
import json
import os
import re
import secrets
import subprocess
import threading
from collections import defaultdict
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import unquote, urlsplit

from fillercut import speakers as S

from . import angles as AN
from . import choices as CH
from . import claude as CL
from . import folders as F
from . import pauses as PZ
from .pipeline import Job, Runner, run_tool
from .store import Store

WEB = Path(__file__).resolve().parent / "web"
MAX_BODY = 1 << 20
TYPES = {".html": "text/html; charset=utf-8", ".css": "text/css; charset=utf-8",
         ".js": "text/javascript; charset=utf-8", ".png": "image/png", ".svg": "image/svg+xml",
         ".wav": "audio/wav", ".json": "application/json"}
CSP = ("default-src 'self'; script-src 'self'; style-src 'self' 'unsafe-inline'; "
       "img-src 'self' data:; media-src 'self'; connect-src 'self'; frame-ancestors 'none'")


CLAUDE_SETUP = ("Claude Code isn't set up on this Mac. To use Claude here: 1) install Claude Code "
                "(open the Code tab in the Claude app once, or see claude.com/claude-code), "
                "2) sign in, 3) press the Claude toggle again. Until then the Filler Cutter works with Claude off.")

class NotFound(Exception):
    pass


class Bad(Exception):
    pass


class App:
    def __init__(self, root, to_delete, skill_dir, tool, claude_path, ask, build, ping, opener):
        self.root, self.skill_dir = Path(root), Path(skill_dir)
        self.store = Store(root, to_delete)
        self.tool, self.claude_path = tool, claude_path
        self.ping = ping or CL.ping
        self.opener = opener or (lambda argv: subprocess.Popen(argv, stdin=subprocess.DEVNULL))
        kw = {"ask": ask} if ask else {}
        self.runner = Runner(self.store, tool=tool, claude_path=claude_path, build=build, **kw)
        self.token = secrets.token_urlsafe(32)
        self.locks = defaultdict(threading.Lock)  # one SAVE/MAKE at a time per interview

    # ---- paths ----
    def interview(self, name):
        """An interview folder directly inside root, by name; else NotFound."""
        if not isinstance(name, str) or not name or "/" in name or "\\" in name \
                or name.startswith(".") or name in ("..", "."):
            raise NotFound(name)
        p = self.root / name
        if not p.is_dir() or p.resolve().parent != self.root.resolve():
            raise NotFound(name)
        return p

    def speakers(self):
        return sorted(S.load(self.skill_dir / "speakers.json"))

    def claude(self):
        return self.claude_path or CL.find_claude()

    def claude_problem(self):
        """None if Claude Code answers; else the answer for the page (16 Dec: a clear
        "isn't set up on this Mac" when it's missing or signed out, e.g. on the MacBook)."""
        c = self.claude()
        r = self.ping(c) if c else "setup"
        if r is True:
            return None
        if r == "setup":
            return {"problem": "claude_setup", "message": CLAUDE_SETUP}
        return {"problem": "claude", "message": "Claude isn't reachable. Continue without Claude?"}

    def look(self):
        """The page's class: dark, or light. "system" (the old switch) opens dark."""
        return "light" if self.store.get("theme", "light") == "light" else "dark"

    # ---- API ----
    def state(self):
        slots = []
        for s in self.store.slots():
            slots.append(None if s is None else s.__dict__.copy())
        return {"slots": slots, "folders": self.store.new_folders(), "speakers": self.speakers(),
                "progress": dict(self.runner.progress), "claude_on": self.store.get("claude_on", True),
                "theme": self.store.get("theme", "light"), "root": str(self.root),
                "last": self.store.get("last", {})}

    def review(self, name):
        d = self.interview(name)
        p = d / "review" / "rows.json"
        if not p.exists():
            raise NotFound(name)
        data = json.loads(p.read_text())
        s = self.store.slot(name)
        if s:
            self.store.touch(name)
        data["slot"] = s.__dict__.copy() if s else None
        data["made"] = sorted((x.name for x in d.iterdir() if CH.VERSION.search(x.name)),
                              key=lambda n: int(CH.VERSION.search(n).group(1)))
        data["claude_on"] = self.store.get("claude_on", True)
        data["theme"] = self.store.get("theme", "light")
        return data

    def angles_list(self):
        """Interview folders that have a cut file, most recently changed first."""
        found = [p for p in self.root.iterdir() if self.store.is_interview(p) and AN.source(p)]
        return [p.name for p in sorted(found, key=lambda p: p.stat().st_mtime, reverse=True)]

    def angles(self, name):
        d = self.interview(name)
        cut = AN.source(d)
        layouts = self.store.get("layouts", {})
        if cut is None:
            return {"error": "No Final Cut project in this folder.", "layouts": layouts}
        try:
            desc = AN.describe(cut)
        except Exception as e:  # an unreadable cut file is shown, not a crash
            return {"error": f"Couldn't read {cut.name}: {e}", "layouts": layouts}
        saved = d / "report" / "angles choices.json"
        choices = AN.guess(desc)
        if saved.exists():
            try:
                choices.update(json.loads(saved.read_text()))
            except ValueError:
                pass
        return {**desc, "choices": choices, "roles": AN.ROLES, "layouts": layouts, "use": AN.uses_angles(d),
                "choice": AN.use_choice(d)}

    def _angles_run(self, name, body, use):
        """preview: plan and show the shots (saves the choices). use: the same, then
        Export includes angle switching; {"off": true} takes it out again."""
        if self.runner.busy and self.runner.progress.get("name") == name:
            return {"error": "This interview is still running."}, 409
        d = self.interview(name)
        with self.locks[name]:
            if use and body.get("off"):
                AN.set_use(d, False)
                return {"ok": True, "use": False}
            try:
                r = AN.run(d, body, make=False)
            except AN.AnglesError as e:
                return {"error": str(e)}, 400
            if use:
                AN.set_use(d, True)
            return {**r, "use": AN.uses_angles(d)}

    # ---- Long pauses (1.2, 27 Dec) ----
    def pauses_find(self, name):
        d = self.interview(name)
        if self.runner.busy and self.runner.progress.get("name") == name:
            return {"error": "This interview is still running."}, 409
        with self.locks[name]:
            return PZ.find(d, self._pause_audio(name, d))

    def _pause_audio(self, name, d):
        """The WAV(s) this interview was run with: both mics, or the one mixed mic."""
        s = self.store.slot(name)
        try:
            c = F.check_folder(d, s.mic if s and s.mic in ("mixed", "two") else None)
        except Exception:
            return None
        wavs = [w for w in (c.host_wav, c.guest_wav) if w] or c.wavs[:1]
        return [Path(w) for w in wavs] or None

    # ---- the one Export (main page) ----
    def _filler_ready(self, name):
        s = self.store.slot(name)
        return s is not None and (s.status == "REVIEW" or s.status.startswith("CUT"))

    def exports(self):
        """Interviews with something to export: the filler cut, angle switching, or both."""
        out = []
        for p in sorted(self.root.iterdir(), key=lambda p: p.stat().st_mtime, reverse=True):
            if not self.store.is_interview(p):
                continue
            filler, angles = self._filler_ready(p.name), AN.uses_angles(p)
            if filler or angles:
                out.append({"name": p.name, "filler": filler, "angles": angles})
        return {"exports": out}

    def export(self, name):
        d = self.interview(name)
        if self.runner.busy and self.runner.progress.get("name") == name:
            return {"error": "This interview is still running."}, 409
        filler, angles = self._filler_ready(name), AN.uses_angles(d)
        if not (filler or angles):
            return {"error": "Nothing to export yet: finish the review, or choose “Use in export” "
                             "on the Angle switching page."}, 409
        with self.locks[name]:
            r = {"made": []}
            src = None
            if filler:
                s = self.store.slot(name)
                project = Path(s.project) if s.project else F.find_project(d)[0]
                try:
                    c = CH.make_fcp(d, project, s.host_as, s.guest_as, tool=self.tool,
                                    extra=PZ.cut_args(d))  # 1.2: the long pauses you trim
                except (CH.ChoiceError, FileExistsError) as e:
                    return {"error": str(e)}, 400
                self.store.update(name, status=f"CUT v{c['version']}")
                self.store.touch(name)
                if c.get("valid") is False:
                    return {"error": f"Made “{Path(c['file']).name}”, but it failed Final Cut Pro's check, "
                                     f"so don't import it. Tell Claude. {c.get('message', '')}"}, 400
                r.update(cuts=c["cuts"], markers=c["markers"], saved_s=c["saved_s"], pauses=c.get("pauses", 0))
                r["made"].append(c["file"])
                src = c["file"]
            if angles:
                saved = d / "report" / "angles choices.json"
                try:
                    choices = json.loads(saved.read_text())
                    a = AN.run(d, choices, make=True, src=src)
                except (OSError, ValueError) as e:
                    return {"error": f"The angle choices couldn't be read: {e}", **r}, 400
                except AN.AnglesError as e:
                    return {"error": str(e), **r}, 400
                r["summary"] = a["summary"]
                r["made"].append(a["file"])
            r["file"] = r["made"][-1]
            r["what"] = "both" if filler and angles else ("filler" if filler else "angles")
            return r

    def _patch_rows(self, d, choices):
        """After a save: the review data shows what was saved, as the commands
        wrote it into fillers.json (who, approved, force; each person's setting)."""
        p = d / "review" / "rows.json"
        if not p.exists():
            return
        data = json.loads(p.read_text())
        who = {int(k): v for k, v in (choices.get("who") or {}).items()}
        appr = set(choices.get("fs_cut", [])) | set(choices.get("dk_on", []))
        cut, skip = set(choices.get("cut", [])), set(choices.get("dont_cut", []))
        for r in data["rows"]:
            n = r["n"]
            if n in who:
                r["who"], r["who_unsure"] = who[n], False
            if r.get("fs"):
                r["approved"] = n in appr
            r["force"] = True if n in cut else (False if n in skip else None)
        by = {s.get("who") or "": s for s in choices.get("settings", [])}
        for g in data["groups"]:
            s = by.get(g["key"])
            if s:
                g["n"], g["likely"] = int(s["frames"]), bool(s.get("likely"))
        p.write_text(json.dumps(data, indent=1))

    def post(self, route, body):
        if route == "/api/theme":
            t = body.get("theme")
            if t not in ("light", "dark", "system"):
                raise Bad("theme is light or dark")
            self.store.set("theme", t)
            return {"ok": True}
        if route == "/api/claude":
            if body.get("on"):
                bad = self.claude_problem()
                if bad:
                    return {"ok": False, **bad}
                self.store.set("claude_on", True)
            else:
                self.store.set("claude_on", False)
            return {"ok": True, "claude_on": self.store.get("claude_on")}
        if route == "/api/check":
            mic = body.get("mic")
            if mic not in ("mixed", "two", None):
                raise Bad("mic is mixed or two")
            return F.as_dict(F.check_folder(self.interview(body.get("folder")), mic))
        if route == "/api/trim":
            mic = body.get("mic")
            c = F.check_folder(self.interview(body.get("folder")), mic if mic in ("mixed", "two") else None)
            made = F.trim(c)
            again = F.check_folder(c.folder, c.mic)
            return {"made": [p.name for p in made], "check": F.as_dict(again)}
        if route == "/api/speaker":
            name = (body.get("name") or "").strip()
            note = (body.get("note") or "").strip()
            if not name or len(name) > 60 or not re.fullmatch(r"[\w .,'()&+-]+", name):
                raise Bad("Use letters, numbers and spaces for the name")
            if name.lower() in (s.lower() for s in self.speakers()):
                return {"ok": False, "error": f"{name} is already saved"}
            argv = ["speaker", name, "2", "--likely-ums"] + (["--note", note] if note else [])
            code, out = self.tool(argv, self.root / ".app" / "speakers.log")
            if code != 0:
                raise Bad(out.strip().splitlines()[-1] if out.strip() else "couldn't save")
            return {"ok": True, "speakers": self.speakers()}
        if route == "/api/start":
            d = self.interview(body.get("folder"))
            mic, host, guest = body.get("mic"), body.get("host"), body.get("guest")
            if mic not in ("mixed", "two"):
                raise Bad("Choose Mixed mic or Two mics")
            if not isinstance(host, str) or not host.strip():
                raise Bad("Choose the Host")
            if guest is not None and (not isinstance(guest, str) or not guest.strip()):
                raise Bad("Choose the Guest, or None")
            if mic == "two" and guest is None:
                raise Bad("Two mics need a Guest")
            # check the folder before taking a slot (a 5th interview moves the oldest out)
            c = F.check_folder(d, mic)
            if c.problems:
                raise Bad(c.problems[0].message)
            # a person named by the WAV who isn't saved yet: save them first, as the + key does
            # starting from the last tuned settings for that role (Host from the last Host, Guest from the last Guest)
            saved = {s.lower() for s in self.speakers()}
            tuned = S.load(self.skill_dir / "speakers.json")
            last = self.store.get("last", {}) or {}
            roles = [("host", host.strip())] + ([("guest", guest.strip())] if guest else [])
            for role, who in roles:
                if who.lower() not in saved:
                    if len(who) > 60 or not re.fullmatch(r"[\w .,'()&+-]+", who):
                        raise Bad(f"Can't save the speaker “{who}”: use letters, numbers and spaces")
                    argv = ["speaker", who, "2", "--likely-ums"]
                    src = last.get(role)
                    if src and src in tuned:
                        v = tuned[src]
                        argv = ["speaker", who, f"{float(v['min_clear']):g}",
                                "--likely-ums" if v.get("likely_ums", S.DEFAULT_LIKELY_UMS) else "--no-likely-ums",
                                "--note", f"started from {src}'s settings"]
                    code, out = self.tool(argv, self.root / ".app" / "speakers.log")
                    if code != 0:
                        raise Bad(f"Couldn't save the speaker “{who}”")
                    saved.add(who.lower())
            job = Job(d, mic, host.strip(), guest.strip() if guest else None,
                      bool(self.store.get("claude_on", True)))
            err = self.runner.start(job)
            if err:
                return {"error": err}, 409
            self.store.set("last", {"mic": mic, "host": job.host_as, "guest": job.guest_as})
            return {"ok": True, "moved": self.runner.progress.get("moved")}
        if route == "/api/retry":
            name = body.get("name")
            self.interview(name)
            on = bool(self.store.get("claude_on", True))
            bad = self.claude_problem() if on and not self.runner.busy else None
            if bad:
                return {"error": bad["message"], "problem": bad["problem"]}, 409
            err = self.runner.resume(name, claude_on=on)
            if err:
                return {"error": err}, 409
            return {"ok": True}
        if route == "/api/reveal":
            if not body.get("file"):
                self.opener(["open", str(self.root)])
                return {"ok": True}
            # 16 Dec: Show in Finder after Export, with the new file highlighted (only inside the interviews)
            root = self.root.resolve()
            f = (self.root / str(body.get("name") or "") / str(body["file"])).resolve()
            if root not in f.parents or f.parent == root or not f.is_file():
                raise Bad("That file isn't in your Filler Cutter Files folder")
            self.opener(["open", "-R", str(f)])
            return {"ok": True}
        if route == "/api/layouts":
            name = (body.get("name") or "").strip()
            if not name or len(name) > 60 or not isinstance(body.get("choices"), dict):
                raise Bad("Give the layout a name")
            layouts = dict(self.store.get("layouts", {}))
            layouts[name] = body["choices"]
            self.store.set("layouts", layouts)
            return {"ok": True, "layouts": layouts}
        m = re.fullmatch(r"/api/angles/(.+)/(preview|use)", route)
        if m:
            return self._angles_run(unquote(m.group(1)), body, m.group(2) == "use")
        m = re.fullmatch(r"/api/pauses/(.+)/find", route)
        if m:
            return self.pauses_find(unquote(m.group(1)))
        m = re.fullmatch(r"/api/pauses/(.+)", route)
        if m:
            name = unquote(m.group(1))
            d = self.interview(name)
            with self.locks[name]:
                return PZ.save(d, body)
        m = re.fullmatch(r"/api/export/(.+)", route)
        if m:
            return self.export(unquote(m.group(1)))
        m = re.fullmatch(r"/api/(save)/(.+)", route)
        if m:
            what, name = m.group(1), unquote(m.group(2))
            d = self.interview(name)
            s = self.store.slot(name)
            if s is None:
                raise NotFound(name)
            with self.locks[name]:
                return self._save_make(what, name, d, body)
        raise NotFound(route)

    def _save_make(self, what, name, d, body):
        s = self.store.slot(name)
        if self.runner.busy and self.runner.progress.get("name") == name:
            return {"error": "This interview is still running."}, 409
        if not (s.status == "REVIEW" or s.status.startswith("CUT")):
            return {"error": "The review isn't ready: go back to the interviews and press Try again."}, 409
        rows = d / "review" / "rows.json"
        built = json.loads(rows.read_text()).get("build") if rows.exists() else None
        if body.get("build") != built:
            return {"error": "This review was rebuilt after this page opened. Reload the page, then "
                             "make your choices again (nothing was saved)."}, 409
        try:
            CH.save_choices(d, body, tool=self.tool)
        except CH.ChoiceError as e:
            return {"error": f"Couldn't save: {e}"}, 400
        self._patch_rows(d, body)
        self.store.touch(name)
        return {"ok": True}


def _page(file, **fields):
    text = (WEB / file).read_text()
    for k, v in fields.items():
        text = text.replace("{{" + k + "}}", html.escape(v, quote=True))
    return text


class Handler(BaseHTTPRequestHandler):
    server_version = "FillerCutter"

    def log_message(self, *a):
        pass

    @property
    def app(self) -> App:
        return self.server.app

    def _origins(self):
        port = self.server.server_address[1]
        return (f"127.0.0.1:{port}", f"localhost:{port}")

    def same_origin(self):
        if self.headers.get("Host", "") not in self._origins():
            return False
        origin = self.headers.get("Origin")
        if origin and origin not in tuple("http://" + h for h in self._origins()):
            return False
        return self.headers.get("Sec-Fetch-Site", "same-origin") in ("same-origin", "none")

    def _head(self, code, ctype, length, extra=()):
        self.send_response(code)
        self.send_header("Content-Type", ctype)
        self.send_header("Content-Length", str(length))
        self.send_header("Cache-Control", "no-cache")
        self.send_header("X-Content-Type-Options", "nosniff")
        self.send_header("Referrer-Policy", "no-referrer")
        self.send_header("Content-Security-Policy", CSP)
        for k, v in extra:
            self.send_header(k, v)
        self.end_headers()

    def send_json(self, obj, code=200):
        body = json.dumps(obj, ensure_ascii=False).encode()
        self._head(code, "application/json; charset=utf-8", len(body))
        self.wfile.write(body)

    def send_text(self, text, ctype, code=200):
        body = text.encode()
        self._head(code, ctype, len(body))
        self.wfile.write(body)

    def send_file(self, path: Path):
        size = path.stat().st_size
        start, end, code = 0, size - 1, 200
        m = re.match(r"bytes=(\d*)-(\d*)$", self.headers.get("Range", ""))
        if m and size:
            if m.group(1):
                start = int(m.group(1))
                end = int(m.group(2)) if m.group(2) else size - 1
            elif m.group(2):
                start = max(0, size - int(m.group(2)))
            end = min(end, size - 1)
            if start > end:
                self._head(416, "text/plain", 0, [("Content-Range", f"bytes */{size}")])
                return
            code = 206
        extra = [("Accept-Ranges", "bytes")]
        if code == 206:
            extra.append(("Content-Range", f"bytes {start}-{end}/{size}"))
        self._head(code, TYPES.get(path.suffix.lower(), "application/octet-stream"), end - start + 1, extra)
        with path.open("rb") as fh:
            fh.seek(start)
            left = end - start + 1
            while left > 0:
                chunk = fh.read(min(1 << 16, left))
                if not chunk:
                    break
                try:
                    self.wfile.write(chunk)
                except (BrokenPipeError, ConnectionResetError):
                    return
                left -= len(chunk)

    def _clip(self, raw_path):
        """/files/<name>/review/clips/<file>: only a WAV inside that folder."""
        m = re.fullmatch(r"/files/([^/]+)/review/clips/([^/]+)", raw_path)
        if not m:
            raise NotFound(raw_path)
        name, file = unquote(m.group(1)), unquote(m.group(2))
        if "/" in file or "\\" in file or file.startswith(".") or not file.lower().endswith(".wav"):
            raise NotFound(file)
        clips = (self.app.interview(name) / "review" / "clips").resolve()
        p = (clips / file).resolve()
        if p.parent != clips or not p.is_file():
            raise NotFound(file)
        return p

    def do_GET(self):
        raw = urlsplit(self.path).path
        try:
            if raw in ("/", "/index.html"):
                return self.send_text(_page("start.html", TOKEN=self.app.token, THEME=self.app.look()), TYPES[".html"])
            if raw == "/angles":
                return self.send_text(_page("angles.html", TOKEN=self.app.token, THEME=self.app.look()), TYPES[".html"])
            if raw in ("/review", "/review/"):  # 1.1 (17 Dec): the blank Review page, before any interview
                return self.send_text(_page("review.html", TOKEN=self.app.token, NAME="", THEME=self.app.look()), TYPES[".html"])
            if raw in ("/pauses", "/pauses/"):  # 1.2 (27 Dec): Long pauses, before any interview
                return self.send_text(_page("pauses.html", TOKEN=self.app.token, NAME="", THEME=self.app.look()), TYPES[".html"])
            if raw.startswith("/pauses/"):
                name = unquote(raw[len("/pauses/"):])
                self.app.interview(name)
                return self.send_text(_page("pauses.html", TOKEN=self.app.token, NAME=name, THEME=self.app.look()), TYPES[".html"])
            if raw.startswith("/review/"):
                name = unquote(raw[len("/review/"):])
                self.app.interview(name)
                return self.send_text(_page("review.html", TOKEN=self.app.token, NAME=name, THEME=self.app.look()), TYPES[".html"])
            if raw.startswith("/web/"):
                f = unquote(raw[len("/web/"):])
                p = (WEB / f).resolve()
                if p.parent != WEB.resolve() and WEB.resolve() not in p.parents or not p.is_file() \
                        or p.suffix not in TYPES:
                    raise NotFound(f)
                return self.send_file(p)
            if not self.same_origin():
                return self.send_json({"error": "not allowed"}, 403)
            if raw.startswith("/files/"):
                return self.send_file(self._clip(raw))
            if raw == "/api/state":
                return self.send_json(self.app.state())
            if raw == "/api/exports":
                return self.send_json(self.app.exports())
            if raw == "/api/angles-list":
                return self.send_json({"interviews": self.app.angles_list()})
            if raw.startswith("/api/angles/"):
                return self.send_json(self.app.angles(unquote(raw[len("/api/angles/"):])))
            if raw.startswith("/api/pauses/"):
                return self.send_json(PZ.data(self.app.interview(unquote(raw[len("/api/pauses/"):]))))
            if raw.startswith("/api/review/"):
                return self.send_json(self.app.review(unquote(raw[len("/api/review/"):])))
            if raw.startswith("/api/log/"):
                name = unquote(raw[len("/api/log/"):])
                d = self.app.interview(name)
                s = self.app.store.slot(name)
                log = Path(s.log) if s and s.log else None
                if not log or (d / "report").resolve() != log.resolve().parent or not log.is_file():
                    return self.send_json({"log": "No details were saved for this step."})
                return self.send_json({"log": log.read_text()[-20000:]})
            raise NotFound(raw)
        except NotFound:
            return self.send_json({"error": "not found"}, 404)
        except Exception as e:  # never fail silently
            return self.send_json({"error": f"{type(e).__name__}: {e}"}, 500)

    def do_POST(self):
        if not self.same_origin() or not secrets.compare_digest(
                self.headers.get("X-FC-Token", ""), self.app.token):
            return self.send_json({"error": "not allowed"}, 403)
        if not self.headers.get("Content-Type", "").startswith("application/json"):
            return self.send_json({"error": "json only"}, 415)
        n = int(self.headers.get("Content-Length", 0) or 0)
        if n <= 0 or n > MAX_BODY:
            return self.send_json({"error": "bad size"}, 413)
        try:
            body = json.loads(self.rfile.read(n))
            if not isinstance(body, dict):
                raise Bad("expected an object")
            result = self.app.post(urlsplit(self.path).path, body)
            code = 200
            if isinstance(result, tuple):
                result, code = result
            return self.send_json(result, code)
        except NotFound:
            return self.send_json({"error": "not found"}, 404)
        except (Bad, ValueError) as e:
            return self.send_json({"error": str(e)}, 400)
        except Exception as e:
            return self.send_json({"error": f"{type(e).__name__}: {e}"}, 500)


def make_server(port, root, to_delete, skill_dir, tool=run_tool, claude_path=None, ask=None,
                build=None, ping=None, opener=None) -> ThreadingHTTPServer:
    Path(root).mkdir(parents=True, exist_ok=True)
    srv = ThreadingHTTPServer(("127.0.0.1", port), Handler)
    srv.daemon_threads = True
    srv.app = App(root, to_delete, skill_dir, tool, claude_path, ask, build, ping, opener)
    return srv

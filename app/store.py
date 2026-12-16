"""Interviews and the 4-slot rule, plus the app's own settings.

State lives in <root>/.app/state.json. When a 5th interview starts, the one
worked on longest ago is MOVED to To delete (never deleted)."""
import json
import os
import shutil
import threading
from dataclasses import asdict, dataclass, fields
from datetime import datetime
from pathlib import Path


@dataclass
class Slot:
    number: int
    name: str
    people: str = ""
    worked: str = ""
    status: str = "1/7"   # "REVIEW", "CUT vN", "n/7", "WAIT", "ERROR"
    step: int = 0
    message: str = ""
    mic: str = ""
    host_as: str = ""
    guest_as: str | None = None
    project: str = ""
    claude_on: bool = True
    folder: str = ""      # the interview folder (normally root/name)
    problem: str = ""     # the last step's problem, for ERROR
    log: str = ""         # the log of the step that failed


_FIELDS = {f.name for f in fields(Slot)}


class Store:
    def __init__(self, root, to_delete, keep=4, now=datetime.now):
        self.root, self.to_delete, self.keep, self.now = Path(root), Path(to_delete), keep, now
        self.file = self.root / ".app" / "state.json"
        self.lock = threading.RLock()
        self._load()

    # ---- state file ----
    def _load(self):
        self.data = {"slots": {}, "settings": {}}
        if not self.file.exists():
            return
        try:
            d = json.loads(self.file.read_text())
            slots = {int(k): Slot(**{a: b for a, b in v.items() if a in _FIELDS})
                     for k, v in d.get("slots", {}).items()}
            self.data = {"slots": slots, "settings": dict(d.get("settings", {}))}
        except (ValueError, TypeError, AttributeError):
            bad = self.file.with_name("state (unreadable).json")
            n = 1
            while bad.exists():
                n += 1
                bad = self.file.with_name(f"state (unreadable {n}).json")
            self.file.rename(bad)

    def _save(self):
        self.file.parent.mkdir(parents=True, exist_ok=True)
        out = {"slots": {str(k): asdict(v) for k, v in self.data["slots"].items()},
               "settings": self.data["settings"]}
        tmp = self.file.with_name("state.json.tmp")
        tmp.write_text(json.dumps(out, indent=1))
        os.replace(tmp, self.file)

    # ---- settings ----
    def get(self, key, default=None):
        with self.lock:
            return self.data["settings"].get(key, default)

    def set(self, key, value):
        with self.lock:
            self.data["settings"][key] = value
            self._save()

    # ---- slots ----
    def slots(self):
        with self.lock:
            return [self.data["slots"].get(n) for n in range(1, self.keep + 1)]

    def slot(self, name):
        with self.lock:
            return next((s for s in self.data["slots"].values() if s.name == name), None)

    def is_interview(self, p):
        """A folder in the interviews folder that is an interview (not hidden, not To delete)."""
        p = Path(p)
        return p.is_dir() and not p.name.startswith(".") and p.resolve() != self.to_delete.resolve()

    def new_folders(self):
        taken = {s.name for s in self.data["slots"].values()}
        if not self.root.is_dir():
            return []
        found = [p for p in self.root.iterdir() if self.is_interview(p) and p.name not in taken]
        return [p.name for p in sorted(found, key=lambda p: p.stat().st_mtime, reverse=True)]

    def _stamp(self):
        return self.now().isoformat(timespec="microseconds")

    def _move_out(self, name):
        """Move an interview folder to To delete. Returns the new path or None."""
        src = self.root / name
        if not src.exists():
            return None
        self.to_delete.mkdir(parents=True, exist_ok=True)
        dest = self.to_delete / name
        if dest.exists():
            day = self.now().strftime("%Y-%m-%d")
            dest = self.to_delete / f"{name} (moved {day})"
            n = 1
            while dest.exists():
                n += 1
                dest = self.to_delete / f"{name} (moved {day}, {n})"
        shutil.move(str(src), str(dest))
        return dest

    def start(self, name, people):
        """Put an interview in a slot (its own, a free one, or the oldest's).
        Returns (slot, name of the interview moved to To delete, or None)."""
        with self.lock:
            slots = self.data["slots"]
            moved = None
            old = self.slot(name)
            if old:
                number = old.number
            else:
                free = [n for n in range(1, self.keep + 1) if n not in slots]
                if free:
                    number = free[0]
                else:
                    oldest = min(slots.values(), key=lambda s: s.worked)
                    number = oldest.number
                    if self._move_out(oldest.name):
                        moved = oldest.name
            slots[number] = Slot(number=number, name=name, people=people, worked=self._stamp(),
                                 status="1/7", step=0)
            self._save()
            return slots[number], moved

    def touch(self, name):
        with self.lock:
            s = self.slot(name)
            if s:
                s.worked = self._stamp()
                self._save()

    def update(self, name, **changes):
        with self.lock:
            s = self.slot(name)
            if s is None:
                raise KeyError(name)
            for k, v in changes.items():
                if k not in _FIELDS:
                    raise AttributeError(k)
                setattr(s, k, v)
            self._save()
            return s

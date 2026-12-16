"""Step 7: the review screen's data. Uses the tested row and clip code in
fillercut/review.py (build_rows), so counts and clips match the old page."""
import argparse
import json
import uuid
from pathlib import Path

from fillercut import clearance as C
from fillercut import fcpxml as X
from fillercut import review as V
from fillercut.cli import _settings

from .folders import find_project, storyline_s


def settings_for(host_as, guest_as):
    """who -> (frames, likely), names, exactly as `fillercut review/cut` get them:
    two people use --host-as/--guest-as; one person uses --speaker."""
    if guest_as is None:
        a = argparse.Namespace(speaker=host_as, host_as=None, guest_as=None,
                               min_clear=None, likely_ums=None)
    else:
        a = argparse.Namespace(speaker=None, host_as=host_as, guest_as=guest_as,
                               min_clear=None, likely_ums=None)
    return _settings(a)


def build_review(interview, host_as, guest_as) -> Path:
    interview = Path(interview)
    project = find_project(interview)[0]
    tree = X.load(project)
    info = X.sequence_info(tree)
    fps = 1 / info["frame"]
    settings, names = settings_for(host_as, guest_as)
    out = interview / "review"
    rows, groups, title = V.build_rows(interview / "report" / "fillers.json", out, fps,
                                       info["tc_start"], info["drop_frame"],
                                       settings=settings, names=names, title=interview.name)
    path = out / "rows.json"
    path.write_text(json.dumps({"title": title, "fps": float(fps), "rows": rows, "groups": groups,
                                "max_likely": C.MAX_LIKELY_UM, "build": uuid.uuid4().hex, "timeline_s": storyline_s(tree),
                                "host_as": host_as,
                                "guest_as": guest_as}, indent=1))
    return path

"""python -m app: start the Filler Cutter app on http://127.0.0.1:4181 (this Mac only)."""
import argparse
import os
from pathlib import Path

from .pipeline import ROOT, SKILL_DIR, TO_DELETE
from .server import make_server


p = argparse.ArgumentParser(prog="python -m app")
p.add_argument("--port", type=int, default=4181)
p.add_argument("--root", default=str(ROOT), help="the interviews folder")
p.add_argument("--to-delete", default=str(TO_DELETE))
a = p.parse_args()
# the Mac app keeps speakers.json in a writable settings folder (FILLERCUT_DATA)
srv = make_server(a.port, a.root, a.to_delete, os.environ.get("FILLERCUT_DATA") or SKILL_DIR)
print(f"Filler Cutter on http://127.0.0.1:{a.port}/ (this Mac only). Interviews: {a.root}", flush=True)
try:
    srv.serve_forever()
except KeyboardInterrupt:
    pass

#!/usr/bin/env python3
"""A pretend `claude` for the app's tests.

Reads the plan from the JSON file named by $FAKE_CLAUDE:
  {"outputs": [{"file": "wordcheck.json", "content": "..."} | {"none": true}, ...],
   "result": "ready", "calls": "/path/calls.txt", "sleep": 0}
Call k (counted in `calls`, one argv per line) writes outputs[k] (the last one
repeats) into the current folder and prints a result like the real one.
"""
import json
import os
import sys
import time
from pathlib import Path

plan = json.loads(Path(os.environ["FAKE_CLAUDE"]).read_text())
calls = Path(plan["calls"])
done = calls.read_text().splitlines() if calls.exists() else []
with calls.open("a") as fh:
    fh.write(json.dumps(sys.argv[1:]) + "\n")
time.sleep(plan.get("sleep", 0))
outs = plan.get("outputs") or [{"none": True}]
out = outs[min(len(done), len(outs) - 1)]
if not out.get("none"):
    Path(out["file"]).write_text(out["content"])
print(json.dumps({"type": "result", "is_error": bool(plan.get("is_error")),
                  "result": plan.get("result", "done")}))

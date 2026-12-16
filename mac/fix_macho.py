"""Make a copied python.org Python work from inside the app (16 Dec 2026).

Every program and library that points at /Library/Frameworks/Python.framework/Versions/3.14/...
is changed to point at the same file inside the app (@loader_path/...), thinned to Apple
Silicon only, and signed again (ad hoc).
  python fix_macho.py <the copied Versions/3.14 folder>
"""
import os, subprocess, sys
from pathlib import Path

OLD = "/Library/Frameworks/Python.framework/Versions/3.14"
root = Path(sys.argv[1]).resolve()


def macho(p):
    with open(p, "rb") as f:
        m = f.read(4)
    return m in (b"\xcf\xfa\xed\xfe", b"\xca\xfe\xba\xbe", b"\xbe\xba\xfe\xca", b"\xfe\xed\xfa\xcf")


changed = 0
for p in sorted(root.rglob("*")):
    if p.is_symlink() or not p.is_file() or not macho(p):
        continue
    if "universal" in subprocess.run(["file", str(p)], capture_output=True, text=True).stdout:
        subprocess.run(["lipo", "-thin", "arm64", str(p), "-output", str(p)], check=True)
    deps = subprocess.run(["otool", "-L", str(p)], capture_output=True, text=True).stdout.splitlines()[1:]
    args = []
    for d in deps:
        d = d.strip().split(" (")[0]
        if d.startswith(OLD + "/"):
            target = root / d[len(OLD) + 1:]
            rel = os.path.relpath(target, p.parent)
            args += ["-change", d, "@loader_path/" + rel]
    ident = subprocess.run(["otool", "-D", str(p)], capture_output=True, text=True).stdout.splitlines()[1:]
    if ident and ident[0].startswith(OLD + "/"):
        args += ["-id", "@loader_path/" + p.name]
    if args:
        subprocess.run(["install_name_tool", *args, str(p)], check=True, capture_output=True)
        changed += 1
    subprocess.run(["codesign", "--force", "--sign", "-", str(p)], check=True, capture_output=True)
bad = [str(p) for p in root.rglob("*") if p.is_file() and not p.is_symlink() and macho(p)
       and OLD in subprocess.run(["otool", "-L", str(p)], capture_output=True, text=True).stdout]
print(f"{changed} files relinked; still pointing outside the app: {bad or 'none'}")
sys.exit(1 if bad else 0)

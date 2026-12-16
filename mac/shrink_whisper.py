"""Store the Whisper large-v3 model already shrunk to int8 (16 Dec 2026).

The app always runs Whisper with compute_type="int8": ctranslate2 loads the float16
model.bin and shrinks its weights to int8 in memory every run. This does that same
step once, ahead of time, with ctranslate2's own int8 recipe (per-row absmax, x127,
rounded), so the stored model is about half the size and gives the same words.
Checked afterwards by transcribing the same audio with both and comparing.

  python shrink_whisper.py <float16 model folder> <output folder>
"""
import mmap, shutil, struct, sys
from pathlib import Path

import numpy as np
from ctranslate2.specs import whisper_spec
from ctranslate2.specs.model_spec import _split_scope, index_spec

DTYPES = ("float32", "int8", "int16", "int32", "float16", "bfloat16")


def read(path):
    f = open(path, "rb"); m = mmap.mmap(f.fileno(), 0, access=mmap.ACCESS_READ); pos = 0
    def take(fmt):
        nonlocal pos
        v = struct.unpack_from(fmt, m, pos); pos += struct.calcsize(fmt); return v
    def s():
        nonlocal pos
        (n,) = take("H"); v = m[pos:pos + n - 1].decode(); pos += n; return v
    (version,) = take("I"); assert version == 6, version
    name = s(); (rev,) = take("I"); (nv,) = take("I")
    vars_ = []
    for _ in range(nv):
        vn = s(); (rank,) = take("B"); shape = take("I" * rank); (dt,) = take("B"); (nb,) = take("I")
        vars_.append((vn, shape, DTYPES[dt], m[pos:pos + nb])); pos += nb
    (na,) = take("I"); aliases = [(s(), s()) for _ in range(na)]
    assert pos == len(m), (pos, len(m))
    return name, rev, vars_, aliases


def main(src, out):
    src, out = Path(src), Path(out); out.mkdir(parents=True, exist_ok=True)
    name, rev, vars_, aliases = read(src / "model.bin")
    assert name == "WhisperSpec"
    spec = whisper_spec.WhisperSpec(32, 20, 32, 20)   # large-v3 shape, only used to ask "is this quantizable?"
    def quantizable(vn):
        scope, key = vn.rsplit("/", 1) if "/" in vn else ("", vn)
        try:
            return hasattr(index_spec(spec, scope), key + "_scale")
        except Exception:
            return False
    rows = []
    q = 0
    for vn, shape, dt, buf in vars_:
        if quantizable(vn) and dt in ("float16", "float32") and len(shape) > 0:
            v = np.frombuffer(buf, dtype=dt).reshape(shape).astype(np.float32)
            old = v.shape
            if v.ndim == 3:
                v = v.reshape(v.shape[0], -1)
            amax = np.amax(np.absolute(v), axis=1)
            amax[amax == 0] = 127.0
            amax = np.maximum(amax, np.float32(127) / np.finfo(np.float32).max)
            scale = (127.0 / amax).astype(np.float32)
            v = np.rint(v * np.expand_dims(scale, 1)).astype(np.int8).reshape(old)
            rows.append((vn, v.shape, "int8", v.tobytes()))
            rows.append((vn + "_scale", scale.shape, "float32", scale.tobytes()))
            q += 1
        else:
            rows.append((vn, shape, dt, bytes(buf)))
    with open(out / "model.bin", "wb") as f:
        def ws(t):
            f.write(struct.pack("H", len(t) + 1)); f.write(t.encode()); f.write(b"\0")
        f.write(struct.pack("I", 6)); ws(name); f.write(struct.pack("I", rev)); f.write(struct.pack("I", len(rows)))
        for vn, shape, dt, b in rows:
            ws(vn); f.write(struct.pack("B", len(shape)))
            for d in shape:
                f.write(struct.pack("I", d))
            f.write(struct.pack("B", DTYPES.index(dt))); f.write(struct.pack("I", len(b))); f.write(b)
        f.write(struct.pack("I", len(aliases)))
        for a, b in aliases:
            ws(a); ws(b)
    for extra in ("config.json", "preprocessor_config.json", "tokenizer.json", "vocabulary.json"):
        if (src / extra).exists():
            shutil.copy(src / extra, out / extra)
    print(f"{q} weight tables shrunk to int8; {len(vars_)} variables in, {len(rows)} out; "
          f"{(out / 'model.bin').stat().st_size / 1e9:.2f} GB")


if __name__ == "__main__":
    main(*sys.argv[1:3])

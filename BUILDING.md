# Building Filler Cutter

You need an Apple Silicon Mac with macOS 14 or later, the Xcode command line tools (`xcode-select --install`) and **Python 3.14 from python.org** (installed in `/Library/Frameworks`).

## What's where

- `fillercut/` the filler finder and the Final Cut XML reader and writer
- `app/` the app itself: a small local web server (`python -m app`) and its pages in `app/web/`
- `mac/main.swift` the app window (WebKit), which starts the server and shows its pages
- `mac/build.sh` puts it all together as `Filler Cutter.app`
- `tests/` the tests (`python -m pytest`)
- `guide/` the PDF guide (`guide/build-guide.sh` prints it with Google Chrome)

## 1. Python packages

```bash
/Library/Frameworks/Python.framework/Versions/3.14/bin/python3.14 -m venv ~/.venvs/fillercut
~/.venvs/fillercut/bin/pip install faster-whisper numpy av pyyaml pytest
```

Run the tests from this folder:

```bash
~/.venvs/fillercut/bin/python -m pytest -q
```

You can also run it without building the app: `~/.venvs/fillercut/bin/python -m app` and open http://127.0.0.1:4181/.

## 2. The models (once)

Make a build folder, for example `~/FillerCutterBuild`.

- **Whisper large-v3**, stored as int8: download the CTranslate2 version (`Systran/faster-whisper-large-v3` on Hugging Face), then
  `~/.venvs/fillercut/bin/python mac/shrink_whisper.py <that model folder> ~/FillerCutterBuild/whisper-large-v3-int8`
- **Word timing** (`facebook/wav2vec2-base-960h`, from its `model.safetensors`), folded into one numpy file:
  `fillercut.w2v_numpy.fold(<model.safetensors>, "~/FillerCutterBuild/word-timing/w2v.npz")`, with the model's `vocab.json` next to it.

## 3. FFmpeg (once)

Put Apple Silicon builds of `ffmpeg` and `ffprobe` in `~/FillerCutterBuild/ffmpeg-download/unzipped/`. The released app uses the static builds from https://ffmpeg.martin-riedl.de (FFmpeg 9.1).

## 4. Build the app

```bash
mac/build.sh ~/FillerCutterBuild
```

This makes `~/FillerCutterBuild/Filler Cutter.app` (about 2.1 GB), signed for local use (ad hoc). To share it, zip it:

```bash
ditto -c -k --keepParent ~/FillerCutterBuild/"Filler Cutter.app" "Filler Cutter.zip"
```

## Where the app keeps things

- Interviews: **Movies → Filler Cutter Files** (made if missing), one folder per interview
- Settings: **Library → Application Support → Filler Cutter**
- Log: **Library → Logs → Filler Cutter.log**

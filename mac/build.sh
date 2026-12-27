#!/bin/bash
# Builds the self-contained "Filler Cutter.app" (16 Dec 2026) for Apple Silicon Macs:
# Python, the app, Whisper large-v3 stored as int8, the word-timing model for numpy,
# and ffmpeg/ffprobe, all inside the app. Nothing is installed on the Mac that runs it.
#   ./build.sh <build folder>     (needs the downloaded ffmpeg in <build folder>/ffmpeg-download/unzipped)
set -euo pipefail
SRC="$(cd "$(dirname "$0")" && pwd)"
B="$1"
SKILL="$(cd "$SRC/.." && pwd)"          # this project: app/ and fillercut/
VENV="${FILLERCUT_VENV:-$HOME/.venvs/fillercut}"   # a Python 3.14 venv with the packages in BUILDING.md
PYF=/Library/Frameworks/Python.framework/Versions/3.14
APP="$B/Filler Cutter.app"
C="$APP/Contents"; R="$C/Resources"
[ -e "$APP" ] && mv "$APP" "$B/old build $(date +%H%M%S).app"
mkdir -p "$C/MacOS" "$R/bin" "$R/models/word-timing"

echo "1/8 Python"
rsync -a --exclude 'lib/python3.14/test' --exclude 'lib/python3.14/idlelib' --exclude 'lib/python3.14/tkinter' \
  --exclude 'lib/python3.14/turtledemo' --exclude 'lib/python3.14/ensurepip' --exclude 'lib/python3.14/site-packages' \
  --exclude 'lib/python3.14/lib-dynload/_tkinter*' --exclude 'lib/python3.14/config-*' --exclude '__pycache__' \
  --exclude 'Resources' --exclude 'Frameworks' --exclude 'include' --exclude 'share' --exclude 'bin' --exclude '_CodeSignature' \
  "$PYF/" "$R/python/"
# bin/python3.14 is only a stub that starts Resources/Python.app; use the real interpreter directly
mkdir -p "$R/python/bin" && cp "$PYF/Resources/Python.app/Contents/MacOS/Python" "$R/python/bin/python3.14"
find "$R/python" -type l ! -exec test -e {} \; -delete      # links to parts not copied (headers, certificates)
"$VENV/bin/python" -I "$SRC/fix_macho.py" "$R/python"

echo "2/8 Python packages (no PyTorch, transformers or ONNX Runtime)"
rsync -a --exclude '__pycache__' \
  --exclude 'torch*' --exclude 'functorch' --exclude 'transformers*' --exclude 'sympy*' --exclude 'mpmath*' \
  --exclude 'networkx*' --exclude 'pip' --exclude 'pip-*' --exclude 'setuptools*' --exclude '_distutils_hack' \
  --exclude 'distutils-precedence.pth' --exclude '_pytest' --exclude 'pytest*' --exclude 'py.py' --exclude 'pluggy*' \
  --exclude 'iniconfig*' --exclude 'onnxruntime*' --exclude 'safetensors*' --exclude 'jinja2*' --exclude 'Jinja2*' \
  --exclude 'markupsafe*' --exclude 'MarkupSafe*' --exclude 'pygments*' --exclude 'rich*' --exclude 'markdown_it*' \
  --exclude 'mdurl*' --exclude 'regex*' --exclude 'google*' --exclude 'protobuf*' --exclude 'flatbuffers*' \
  "$VENV/lib/python3.14/site-packages/" "$R/python/lib/python3.14/site-packages/"

echo "3/8 the Filler Cutter itself"
rsync -a --exclude '__pycache__' --exclude 'icon' --exclude 'make_dock_app.sh' "$SKILL/app" "$SKILL/fillercut" "$R/app/"
# only Host and Guest go with the app: new names start from the last Host/Guest used
cat > "$R/app/speakers.json" <<SP
{
 "Guest": {"likely_ums": true, "min_clear": 2.0},
 "Host": {"likely_ums": true, "min_clear": 2.0}
}
SP

echo "4/8 models"
cp -R "$B/whisper-large-v3-int8" "$R/models/"
cp "$B/word-timing/w2v.npz" "$B/word-timing/vocab.json" "$R/models/word-timing/"

echo "5/8 ffmpeg and ffprobe"
if [ -f "$B/ffmpeg-download/unzipped/ffmpeg" ] && [ -f "$B/ffmpeg-download/unzipped/ffprobe" ]; then
  cp "$B/ffmpeg-download/unzipped/ffmpeg" "$B/ffmpeg-download/unzipped/ffprobe" "$R/bin/"
else
  echo "   NOT READY: the downloaded ffmpeg and ffprobe aren't unzipped yet; this build can't be shared"
fi

echo "6/8 the app window, icon, Info.plist"
# 16 Dec: its own window like the Voice Maker (main.swift) instead of a browser tab
swiftc -O -target arm64-apple-macos14.0 -o "$C/MacOS/Filler Cutter" "$SRC/main.swift"
W="$(mktemp -d)"; mkdir "$W/icon.iconset"
for s in 16 32 128 256 512; do
  sips -z $s $s "$SKILL/app/icon/Filler Cutter icon.png" --out "$W/icon.iconset/icon_${s}x${s}.png" >/dev/null
  sips -z $((s*2)) $((s*2)) "$SKILL/app/icon/Filler Cutter icon.png" --out "$W/icon.iconset/icon_${s}x${s}@2x.png" >/dev/null
done
iconutil -c icns "$W/icon.iconset" -o "$R/Filler Cutter.icns"
cat > "$C/Info.plist" <<PL
<?xml version="1.0" encoding="UTF-8"?>
<!DOCTYPE plist PUBLIC "-//Apple//DTD PLIST 1.0//EN" "http://www.apple.com/DTDs/PropertyList-1.0.dtd">
<plist version="1.0"><dict>
  <key>CFBundleName</key><string>Filler Cutter</string>
  <key>CFBundleDisplayName</key><string>Filler Cutter</string>
  <key>CFBundleExecutable</key><string>Filler Cutter</string>
  <key>CFBundleIdentifier</key><string>com.renaudway.fillercutter</string>
  <key>CFBundleIconFile</key><string>Filler Cutter</string>
  <key>CFBundlePackageType</key><string>APPL</string>
  <key>CFBundleShortVersionString</key><string>1.1 (17 Dec 2026)</string>
  <key>CFBundleVersion</key><string>2</string>
  <key>LSMinimumSystemVersion</key><string>14.0</string>
  <key>LSArchitecturePriority</key><array><string>arm64</string></array>
  <key>NSHighResolutionCapable</key><true/>
  <key>NSPrincipalClass</key><string>NSApplication</string>
  <key>NSAppTransportSecurity</key><dict><key>NSAllowsLocalNetworking</key><true/></dict>
</dict></plist>
PL

echo "7/8 ready-made Python files (faster first start)"
PYTHONHOME="$R/python" "$R/python/bin/python3.14" -m compileall -q -j 0 "$R/python/lib/python3.14" "$R/app" >/dev/null || true

echo "8/8 signing (ad hoc; ffmpeg and ffprobe keep their own Apple-notarized signature)"
find "$R/python/lib/python3.14/site-packages" -type f \( -name '*.so' -o -name '*.dylib' -o -perm -u+x \) -print0 |
  while IFS= read -r -d '' f; do
    if file "$f" | grep -q Mach-O; then codesign --force --sign - "$f" >/dev/null 2>&1; fi
  done
codesign --force --sign - "$APP"
codesign --verify --deep --strict "$APP" && echo "signature OK"
du -sh "$APP"

"""Where the app looks for programs such as ffmpeg and ffprobe.

The Dock app starts the app with PATH=/usr/bin:/bin:/usr/sbin:/sbin (macOS's bare minimum),
but Homebrew keeps ffmpeg in /opt/homebrew/bin (Apple silicon) or /usr/local/bin (Intel).
"""
import os

TOOL_FOLDERS = ("/opt/homebrew/bin", "/usr/local/bin")


def tool_path(path=None):
    """The search path with Homebrew's folders added at the end (once)."""
    parts = [p for p in (os.environ.get("PATH", "") if path is None else path).split(os.pathsep) if p]
    return os.pathsep.join(parts + [f for f in TOOL_FOLDERS if f not in parts])

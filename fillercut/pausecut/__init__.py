"""Long-pause trimming for the filler cutter.

Finds long pauses between words, shortens each one to a gap Wayne sets (never
removes it), and lists each pause for review with Trim or Keep whole.
See docs/PAUSES.md.
"""
from .core import (PRESETS, DEFAULTS, find_candidates, settings_from, listed,
                   pause_ranges, merge_ranges, add_pause_cuts, load_doc, save_doc,
                   set_choices, PauseError)

__all__ = ["PRESETS", "DEFAULTS", "find_candidates", "settings_from", "listed",
           "pause_ranges", "merge_ranges", "add_pause_cuts", "load_doc", "save_doc",
           "set_choices", "PauseError"]

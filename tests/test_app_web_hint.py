"""The screens' small rules, run in Node: the Folder list and which keys hold down; and the look."""
import json
import shutil
import subprocess
from pathlib import Path

import pytest

WEB = Path(__file__).parent.parent / "app" / "web"
NODE = shutil.which("node")
pytestmark = pytest.mark.skipif(not NODE, reason="node isn't on this Mac")


def js(expr):
    src = (WEB / "hint.js").read_text()
    out = subprocess.run([NODE, "-e", src + "\nprocess.stdout.write(JSON.stringify(" + expr + "))"],
                         capture_output=True, text=True, timeout=20)
    assert out.returncode == 0, out.stderr
    return json.loads(out.stdout)







def test_show_details_and_try_again_hold_down_two_seconds():
    assert js("[HOLD_MS, holds('Show details'), holds('Try again'), holds('Trim'), holds('Continue')]") == \
        [2000, True, True, False, False]




def test_folder_list_offers_new_folders_then_interviews_to_run_again():
    slots = [{"name": "test 2 copy"}, None, {"name": "test mikes copy"}, None]
    assert js("folderChoices(['Demo ep 12'], " + json.dumps(slots) + ")") == \
        {"fresh": ["Demo ep 12"], "again": ["test 2 copy", "test mikes copy"]}
    assert js("folderChoices([], [null, null, null, null])") == {"fresh": [], "again": []}


def test_no_words_above_start_and_start_is_never_greyed():
    html = (WEB / "start.html").read_text()
    assert html.index("/web/hint.js") < html.index("/web/start.js")
    assert "start-hint" not in html and "start-hint" not in (WEB / "start.js").read_text()
    css = (WEB / "look.css").read_text()
    assert "#start:disabled { opacity: 1" in css


def test_review_filter_keys_are_the_claude_toggle_colour():
    css = (WEB / "look.css").read_text()
    assert ".filters .key { height: 30px; font-size: 12px; padding: 2px 14px 0; background: rgba(255,255,255,.55) }" in css


def test_no_mic_label_above_the_mic_keys():
    html = (WEB / "start.html").read_text()
    assert '<span class="lbl">Mic</span>' not in html and 'data-mic="mixed"' in html and 'data-mic="two"' in html


def _dark_css():
    css = (WEB / "look.css").read_text()
    assert "html.dark {" in css
    return css[css.index("html.dark {"):]


def test_dark_mode_is_warm_charcoal_with_green_and_no_orange():
    dark = _dark_css()
    for v in ("--case1: #211f1d", "--panel: #2f2c2a", "--key: #5a5653", "--keylight: #6e6965", "--lit: #6ff2a0"):
        assert v in dark, v
    assert "#ff6a1f" not in dark and "#ff7a33" not in dark


def test_dark_pressed_keys_get_the_green_edge_but_the_claude_toggle_only_goes_out():
    dark = _dark_css()
    assert "html.dark .key.down, html.dark .big.down" in dark and "inset 0 0 0 1px rgba(111,242,160,.6)" in dark
    assert "html.dark .key.toggle.down { box-shadow: none" in dark


def test_dark_filter_keys_match_the_other_keys():
    assert "html.dark .filters .key:not(.down) { background: var(--key) }" in _dark_css()


def test_switch_reads_light_and_dark():
    common = (WEB / "common.js").read_text()
    assert 'data-t="dark">Dark</span>' in common and 'data-t="system"' not in common
    assert 'document.documentElement.className = t' in common
    for page in ("start.html", "review.html"):
        assert '<html lang="en" class="{{THEME}}">' in (WEB / page).read_text()

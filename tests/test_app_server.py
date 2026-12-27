import json
import os
import re
import shutil
import threading
import urllib.error
import urllib.request
import wave
from pathlib import Path
from urllib.parse import quote

import pytest

from app import server as SV

FIXTURE = Path(__file__).parent / "fixtures" / "multicam.fcpxml"


def _wav(path, seconds=30):
    with wave.open(str(path), "wb") as w:
        w.setnchannels(1)
        w.setsampwidth(2)
        w.setframerate(8000)
        w.writeframes(b"\x00\x00" * 8000 * seconds)


class Tool:
    def __init__(self, gate=None):
        self.calls, self.gate = [], gate

    def __call__(self, argv, log):
        if self.gate and argv[0] == "transcribe":
            self.gate.wait(5)
        self.calls.append(argv)
        if argv[0] == "cut":
            out = Path(argv[argv.index("-o") + 1])
            shutil.copy(FIXTURE, out)
            return 0, f"2 cuts, removed 1.20s (30 frames), 5 markers, 0 labelled false starts -> {out}"
        return 0, "ok"


@pytest.fixture
def app(tmp_path):
    root = tmp_path / "Filler cutter"
    root.mkdir()
    d = root / "Test "
    d.mkdir()
    shutil.copy(FIXTURE, d / "Test .fcpxml")
    _wav(d / "Test .wav")
    gate = threading.Event()
    tool = Tool(gate)
    opened = []
    srv = SV.make_server(0, root, tmp_path / "To delete" / "Filler cutter", tmp_path,
                         tool=tool, claude_path=None, ask=lambda *a, **k: None,
                         build=lambda *a: None, ping=lambda c: False, opener=opened.append)
    t = threading.Thread(target=srv.serve_forever, daemon=True)
    t.start()
    port = srv.server_address[1]
    base = f"http://127.0.0.1:{port}"
    page = urllib.request.urlopen(base + "/").read().decode()
    token = re.search(r'name="fc-token" content="([^"]+)"', page).group(1)

    def call(path, body=None, token=token, origin=base, method=None):
        data = None if body is None else json.dumps(body).encode()
        req = urllib.request.Request(base + path, data=data, method=method or ("POST" if data else "GET"))
        req.add_header("Content-Type", "application/json")
        if token:
            req.add_header("X-FC-Token", token)
        if origin:
            req.add_header("Origin", origin)
        try:
            with urllib.request.urlopen(req) as r:
                raw = r.read()
                return r.status, (json.loads(raw) if r.headers.get_content_type() == "application/json" else raw)
        except urllib.error.HTTPError as e:
            raw = e.read()
            try:
                return e.code, json.loads(raw)
            except ValueError:
                return e.code, raw
    yield type("A", (), {"call": call, "srv": srv, "root": root, "tool": tool, "gate": gate,
                         "opened": opened, "base": base})
    gate.set()
    srv.shutdown()
    srv.server_close()


def test_binds_this_mac_only(app):
    assert app.srv.server_address[0] == "127.0.0.1"


def test_post_without_token_is_refused(app):
    code, _ = app.call("/api/theme", {"theme": "system"}, token=None)
    assert code == 403
    code, _ = app.call("/api/theme", {"theme": "system"}, token="wrong")
    assert code == 403


def test_post_from_another_site_is_refused(app):
    code, _ = app.call("/api/theme", {"theme": "system"}, origin="http://evil.example")
    assert code == 403
    code, _ = app.call("/api/theme", {"theme": "system"})
    assert code == 200


def test_clip_paths_cannot_escape(app):
    clips = app.root / "Test " / "review" / "clips"
    clips.mkdir(parents=True)
    _wav(clips / "001.wav", 1)
    code, body = app.call("/files/" + quote("Test ") + "/review/clips/001.wav")
    assert code == 200 and body[:4] == b"RIFF"
    for bad in ["/files/" + quote("Test ") + "/review/clips/..%2F..%2FTest%20.wav",
                "/files/" + quote("Test ") + "/review/clips/../../Test .wav".replace(" ", "%20"),
                "/files/..%2F/review/clips/001.wav"]:
        code, _ = app.call(bad)
        assert code == 404, bad


def test_state_lists_new_folder_with_trailing_space(app):
    code, st = app.call("/api/state")
    assert code == 200
    assert st["folders"] == ["Test "]
    assert st["slots"] == [None, None, None, None]
    assert st["claude_on"] is True and st["theme"] == "light"


def test_check_folder(app):
    code, c = app.call("/api/check", {"folder": "Test ", "mic": "mixed"})
    assert code == 200 and c["problems"] == [] and c["timeline_s"] == 30.0
    code, _ = app.call("/api/check", {"folder": "../Filler cutter", "mic": "mixed"})
    assert code == 404


def test_start_twice_is_409(app):
    body = {"folder": "Test ", "mic": "mixed", "host": "Sam Host", "guest": "Sam Guest"}
    code, r = app.call("/api/start", body)
    assert code == 200, r
    code, r = app.call("/api/start", body)
    assert code == 409 and "One interview at a time" in r["error"]
    code, st = app.call("/api/state")
    assert st["slots"][0]["name"] == "Test " and st["progress"]["running"] is True
    app.gate.set()


def test_claude_toggle(app, monkeypatch):
    monkeypatch.setattr(SV.CL, "find_claude", lambda *a, **k: None)
    code, r = app.call("/api/claude", {"on": True})     # no Claude Code on this Mac
    assert code == 200 and r["ok"] is False and r["problem"] == "claude_setup"
    assert r["message"].startswith("Claude Code isn't set up on this Mac.")
    assert "sign in" in r["message"] and "Claude off" in r["message"]
    code, r = app.call("/api/claude", {"on": False})
    assert r["ok"] is True
    assert app.call("/api/state")[1]["claude_on"] is False


def test_save_then_make(app):
    d = app.root / "Test "
    (d / "report").mkdir()
    (d / "review").mkdir()
    rows = {"title": "Test ", "fps": 25, "groups": [{"key": "", "label": "Sam", "saved": None, "n": 2, "likely": True}],
            "rows": [{"n": 1, "who": None, "force": None}, {"n": 2, "fs": True, "approved": False, "force": None}],
            "max_likely": 0.8, "host_as": "Sam", "guest_as": None, "build": "b1"}
    (d / "review" / "rows.json").write_text(json.dumps(rows))
    app.srv.app.store.start("Test ", "Sam")
    app.srv.app.store.update("Test ", status="REVIEW", host_as="Sam", guest_as=None,
                             project=str(d / "Test .fcpxml"))
    choices = {"settings": [{"who": "", "speaker": "Sam", "frames": 3, "likely": False}],
               "who": {}, "fs_cut": [2], "dk_on": [], "cut": [1], "dont_cut": [], "build": "b1"}
    code, r = app.call("/api/save/" + quote("Test "), dict(choices, build="old"))
    assert code == 409 and "reload" in r["error"].lower()  # a page older than the review data
    app.srv.app.store.update("Test ", status="ERROR")
    code, r = app.call("/api/save/" + quote("Test "), choices)
    assert code == 409  # not while the review isn't ready
    app.srv.app.store.update("Test ", status="REVIEW")
    assert app.tool.calls == []
    code, r = app.call("/api/save/" + quote("Test "), choices)
    assert code == 200 and r["ok"] is True
    assert [c[0] for c in app.tool.calls] == ["speaker", "approve", "force"]
    # the review data now shows what was saved, so a reload matches
    code, rv = app.call("/api/review/" + quote("Test "))
    assert rv["rows"][0]["force"] is True and rv["rows"][1]["approved"] is True
    assert rv["groups"][0]["n"] == 3 and rv["groups"][0]["likely"] is False
    # the one Export, on the main page: the filler cut alone (no angles chosen)
    assert app.call("/api/exports")[1]["exports"] == [{"name": "Test ", "filler": True, "angles": False}]
    code, m = app.call("/api/export/" + quote("Test "), {})
    assert code == 200, m
    assert m["what"] == "filler" and m["cuts"] == 2 and m["markers"] == 5
    assert Path(m["file"]).name == "Test  (fillers cut v1).fcpxml" and Path(m["file"]).parent == d
    assert app.call("/api/state")[1]["slots"][0]["status"] == "CUT v1"
    assert app.opened == []  # Export never opens Final Cut


def test_review_page_has_name_and_token(app):
    with urllib.request.urlopen(app.base + "/review/" + quote("Test ")) as r:
        html = r.read().decode()
    assert 'name="fc-token"' in html and 'name="fc-interview" content="Test "' in html


def test_unknown_interview_is_404(app):
    code, _ = app.call("/api/review/Nope")
    assert code == 404


def test_start_checks_the_folder_before_taking_a_slot(app):
    code, r = app.call("/api/start", {"folder": "Test ", "mic": "two", "host": "Sam Host", "guest": "Guest 3"})
    assert code == 400 and "only one WAV" in r["error"]
    assert app.call("/api/state")[1]["slots"] == [None, None, None, None]


def test_retry_with_claude_on_checks_claude_first(app):
    app.srv.app.store.start("Test ", "Sam")
    app.srv.app.store.update("Test ", status="ERROR", mic="mixed", host_as="Sam", guest_as=None)
    code, r = app.call("/api/retry", {"name": "Test "})
    assert code == 409 and r["problem"] == "claude"
    assert not app.srv.app.runner.busy


def test_dark_mode_is_saved_and_the_page_opens_dark(app):
    page = urllib.request.urlopen(app.base + "/").read().decode()
    assert '<html lang="en" class="light">' in page
    code, _ = app.call("/api/theme", {"theme": "dark"})
    assert code == 200
    assert app.call("/api/state")[1]["theme"] == "dark"
    for path in ("/", "/review/" + quote("Test ")):
        page = urllib.request.urlopen(app.base + path).read().decode()
        assert '<html lang="en" class="dark">' in page, path
    code, _ = app.call("/api/theme", {"theme": "purple"})
    assert code == 400


def test_the_old_system_setting_opens_dark(app):
    app.call("/api/theme", {"theme": "system"})
    page = urllib.request.urlopen(app.base + "/").read().decode()
    assert '<html lang="en" class="dark">' in page


# ---------- angle switching panel (11 Dec) ----------

def _cut(app):
    d = app.root / "Test "
    shutil.copy(FIXTURE, d / "Test  (fillers cut v1).fcpxml")
    return d


def test_angles_work_on_the_original_project_before_any_cut(app):
    code, r = app.call("/api/angles/" + quote("Test "))
    assert code == 200 and r["cut"] == "Test .fcpxml" and r["use"] is False
    code, _ = app.call("/api/angles/" + quote("Nope"))
    assert code == 404


def test_angles_lists_the_multicam_and_a_guess(app):
    _cut(app)
    code, r = app.call("/api/angles/" + quote("Test "))
    assert code == 200, r
    assert r["cut"] == "Test  (fillers cut v1).fcpxml"
    assert [a["name"] for a in r["angles"]] == ["CamA", "CamB"]
    assert r["choices"]["roles"] == {"CamA": "Host", "CamB": "Guest"}
    assert r["roles"][0] == "Host" and r["layouts"] == {}


def test_angles_use_without_media_drive_is_a_clear_error_and_writes_nothing(app):
    d = _cut(app)
    _, r = app.call("/api/angles/" + quote("Test "))
    sent = dict(r["choices"], mode="speaker")
    before = sorted(p.name for p in d.iterdir())
    code, r = app.call("/api/angles/" + quote("Test ") + "/use", sent)
    assert code == 400 and "media drive" in r["error"]
    assert app.call("/api/exports")[1]["exports"] == []  # not switched on when it can't run
    assert not [n for n in os.listdir(d) if "(angles" in n]
    _, r2 = app.call("/api/angles/" + quote("Test "))
    assert r2["choices"]["mode"] == "speaker"   # the choices are kept for next time
    assert [n for n in sorted(p.name for p in d.iterdir()) if n not in before] == ["report"]


def test_angles_post_needs_the_token(app):
    _cut(app)
    code, _ = app.call("/api/angles/" + quote("Test ") + "/preview", {"mode": "speaker"}, token=None)
    assert code == 403


def test_layouts_are_saved_and_listed(app):
    _cut(app)
    lay = {"roles": {"CamA": "Host", "CamB": "Guest"}, "mode": "speaker"}
    code, r = app.call("/api/layouts", {"name": "Demo Podcast", "choices": lay})
    assert code == 200 and r["layouts"]["Demo Podcast"]["mode"] == "speaker"
    _, r = app.call("/api/angles/" + quote("Test "))
    assert "Demo Podcast" in r["layouts"]
    code, _ = app.call("/api/layouts", {"name": "", "choices": lay})
    assert code == 400


def test_angle_switching_has_its_own_page_and_lists_cut_interviews(app):
    page = urllib.request.urlopen(app.base + "/angles").read().decode()
    assert 'id="angles"' in page and "/web/angles.js" in page and 'name="fc-token"' in page
    start = urllib.request.urlopen(app.base + "/").read().decode()
    assert 'id="angles"' not in start and "/web/angles.js" not in start
    code, r = app.call("/api/angles-list")
    assert code == 200 and r["interviews"] == ["Test "]  # any folder with a Final Cut project
    _cut(app)
    code, r = app.call("/api/angles/" + quote("Test "))
    assert r["cut"] == "Test  (fillers cut v1).fcpxml"  # the newest cut once there is one


def test_start_saves_a_person_named_by_the_wav_who_isnt_saved_yet(app):
    d = app.root / "Two"
    d.mkdir()
    shutil.copy(FIXTURE, d / "Two.fcpxml")
    _wav(d / "Two - 3-4 - All Host.wav")
    _wav(d / "Two - 1-2 - All Guest.wav")
    code, r = app.call("/api/start", {"folder": "Two", "mic": "two", "host": "Host", "guest": "Guest"})
    assert code == 200, r
    made = [c for c in app.tool.calls if c[0] == "speaker"]
    assert made == [["speaker", "Host", "2", "--likely-ums"], ["speaker", "Guest", "2", "--likely-ums"]]


def test_a_new_person_from_the_wav_starts_from_the_last_tuned_settings_for_that_role(app):
    (app.root.parent / "speakers.json").write_text(json.dumps({
        "Sam Host": {"min_clear": 3.0, "likely_ums": False},
        "Guest 3": {"min_clear": 2.5, "likely_ums": True}}))
    app.srv.app.store.set("last", {"mic": "two", "host": "Sam Host", "guest": "Guest 3"})
    d = app.root / "Two"
    d.mkdir()
    shutil.copy(FIXTURE, d / "Two.fcpxml")
    _wav(d / "Two - 3-4 - All Host.wav")
    _wav(d / "Two - 1-2 - All Guest.wav")
    code, r = app.call("/api/start", {"folder": "Two", "mic": "two", "host": "Host", "guest": "Guest"})
    assert code == 200, r
    made = [c for c in app.tool.calls if c[0] == "speaker"]
    assert made == [["speaker", "Host", "3", "--no-likely-ums", "--note", "started from Sam Host's settings"],
                    ["speaker", "Guest", "2.5", "--likely-ums", "--note", "started from Guest 3's settings"]]


# ---------- one Export button (16 Dec) ----------

def test_old_make_and_open_routes_are_gone(app):
    code, _ = app.call("/api/make/" + quote("Test "), {"x": 1})
    assert code == 404
    code, _ = app.call("/api/open/" + quote("Test "), {"file": "x"})
    assert code == 404
    code, _ = app.call("/api/angles/" + quote("Test ") + "/make", {"mode": "speaker"})
    assert code == 404


def test_export_with_nothing_done_says_so(app):
    code, r = app.call("/api/export/" + quote("Test "), {})
    assert code == 409 and "Nothing to export" in r["error"]
    code, r = app.call("/api/exports")
    assert code == 200 and r["exports"] == []


def test_leave_out_works_before_use_was_ever_pressed(app):
    code, r = app.call("/api/angles/" + quote("Test "))
    assert r["choice"] is None
    code, r = app.call("/api/angles/" + quote("Test ") + "/use", {"off": True})
    assert code == 200 and r["use"] is False
    assert app.call("/api/angles/" + quote("Test "))[1]["choice"] is False
    assert app.call("/api/exports")[1]["exports"] == []


def test_claude_installed_but_not_answering_keeps_the_old_message(app, tmp_path):
    fake = tmp_path / "claude"; fake.write_text("x")
    app.srv.app.claude_path = fake
    code, r = app.call("/api/claude", {"on": True})
    assert r == {"ok": False, "problem": "claude", "message": "Claude isn't reachable. Continue without Claude?"}


def test_claude_signed_out_counts_as_not_set_up(app, tmp_path):
    fake = tmp_path / "claude"; fake.write_text("x")
    app.srv.app.claude_path = fake
    app.srv.app.ping = lambda c: "setup"
    code, r = app.call("/api/claude", {"on": True})
    assert r["problem"] == "claude_setup"


def test_default_folders_are_generic():
    from app import pipeline as P
    assert P.ROOT == Path.home() / "Movies" / "Filler Cutter Files"
    assert P.TO_DELETE == P.ROOT / "To delete"


def test_show_in_finder_highlights_the_exported_file(app):
    # 16 Dec (Wayne): after Export, a key shows where the file went
    f = app.root / "Test " / "Test (fillers cut v1).fcpxml"
    f.write_text("<fcpxml/>")
    code, _ = app.call("/api/reveal", {"name": "Test ", "file": f.name})
    assert code == 200 and app.opened[-1] == ["open", "-R", str(f)]


def test_show_in_finder_stays_inside_the_interviews_folder(app):
    for name, file in [("Test ", "../../outside.txt"), ("..", "x"), ("Test ", "missing.fcpxml")]:
        code, _ = app.call("/api/reveal", {"name": name, "file": file})
        assert code == 400
    assert not app.opened
    code, _ = app.call("/api/reveal", {})          # no file: the folder, as before
    assert code == 200 and app.opened[-1] == ["open", str(app.root)]


def test_blank_review_page_opens_with_no_interview(app):
    # 1.1 (17 Dec): the Review page opens before any interview has been run
    for path in ("/review", "/review/"):
        with urllib.request.urlopen(app.base + path) as r:
            page = r.read().decode()
        assert r.status == 200 and 'name="fc-interview" content=""' in page and "SAVE CHOICES" in page


def test_orange_keys_never_look_greyed():
    css = (Path(SV.__file__).parent / "web" / "look.css").read_text()
    assert ".big.orange:disabled, .big.orange.off { opacity: 1 }" in css
    # nothing later in the file greys .big again after that rule
    after = css.split(".big.orange:disabled, .big.orange.off { opacity: 1 }")[1]
    assert ".big:disabled" not in after


def test_nothing_is_greyed_or_hidden():
    # Wayne, 27 Dec: "I don't want anything hidden", and nothing greyed out, on every page
    import re
    from app import angles as AN
    from fillercut.pausecut import core as P
    web = Path(SV.__file__).parent / "web"
    js = {f.name: f.read_text() for f in web.glob("*.js")}
    for name in ("look.css", "pauses.css"):
        text = re.sub(r"/\*.*?\*/", "", (web / name).read_text(), flags=re.S)
        for sel, body in re.findall(r"([^{}]+)\{([^{}]*)\}", text):
            if ":disabled" in sel or ".off" in sel or ".key" in sel or ".big" in sel:
                assert not re.search(r"opacity: *0?\.|pointer-events", body), sel
            if re.search(r"\.(key|big)\b", sel) and "[hidden]" not in sel:
                assert "display: none" not in body, sel
    # keys are only ever held while they work (Export, a shot list), never switched off for a state
    for name in ("pauses.js", "review.js"):
        assert "disabled" not in js[name].replace('$("find").disabled = true', ""), name
        assert '"off"' not in js[name] and "fb.hidden" not in js[name]
    assert '$("filters").hidden' not in js["pauses.js"] and '$("find").hidden' not in js["pauses.js"]
    # the empty Angle switching page shows the real defaults
    e = re.search(r"const EMPTY = \{(.*?)\};", js["angles.js"], re.S).group(1)
    for k, v in AN.PACING.items():
        assert f"{k}: {v:g}" in e
    assert "disabled" not in (web / "pauses.html").read_text() + (web / "angles.html").read_text()
    js = js["pauses.js"]
    # with no interview the page shows the real defaults
    d = P.DEFAULTS
    assert (f'settings: {{preset: "{d["preset"]}", over: {d["over"]:g}, keep_frames: {d["keep_frames"]}, '
            f'fps: {d["fps"]:g}, between: true, on: false}}') in js
    assert f"ranges: {{over: [{P.OVER_RANGE[0]:g}, {P.OVER_RANGE[1]:g}], keep_s: {P.KEEP_SECONDS_MAX:g}}}" in js


# ---- 1.2 (27 Dec 2026): Long pauses ----

def test_long_pauses_pages(app):
    with urllib.request.urlopen(app.base + "/pauses/" + quote("Test ")) as r:
        html = r.read().decode()
    assert 'name="fc-token"' in html and 'name="fc-interview" content="Test "' in html
    with urllib.request.urlopen(app.base + "/pauses") as r:  # before any interview, like Review
        assert 'name="fc-interview" content=""' in r.read().decode()
    with pytest.raises(urllib.error.HTTPError) as e:
        urllib.request.urlopen(app.base + "/pauses/Nope")
    assert e.value.code == 404


def test_long_pauses_api_needs_the_token(app):
    code, x = app.call("/api/pauses/" + quote("Test "))
    assert code == 200 and x["found"] is False and x["words"] is False
    assert app.call("/api/pauses/" + quote("Test ") + "/find", {}, token=None)[0] == 403
    assert app.call("/api/pauses/" + quote("Test "), {"settings": {}}, token=None)[0] == 403
    code, r = app.call("/api/pauses/" + quote("Test ") + "/find", {})
    assert code == 400 and "transcript" in r["error"]  # a plain sentence, not a crash


def _ready(app):
    d = app.root / "Test "
    (d / "report").mkdir(exist_ok=True)
    (d / "report" / "fillers.json").write_text(json.dumps({"fillers": []}))
    app.srv.app.store.start("Test ", "Sam")
    app.srv.app.store.update("Test ", status="REVIEW", host_as="Sam", guest_as=None,
                             project=str(d / "Test .fcpxml"))
    return d


def test_export_trims_the_chosen_pauses(app):
    d = _ready(app)
    doc = {"version": 1, "settings": {"preset": "natural", "over": 2.0, "keep_frames": 25, "fps": 25.0, "between": True, "on": True},
           "choices": {}, "skipped": [],
           "candidates": [{"id": "p3000", "n": 1, "start": 3.0, "end": 6.0, "len": 3.0, "silent": [3.1, 5.9],
                           "who_before": None, "who_after": None, "between": False, "before": "a", "after": "b"}]}
    (d / "report" / "pauses.json").write_text(json.dumps(doc))
    code, m = app.call("/api/export/" + quote("Test "), {})
    assert code == 200, m
    cut = next(c for c in app.tool.calls if c[0] == "cut")
    assert cut[-2:] == ["--pauses", str(d / "report" / "pauses.json")]
    # Trim long pauses switched off, or never touched: Export leaves the pauses alone
    for off in ({"on": False}, {}):
        (d / "report" / "pauses.json").write_text(json.dumps(
            {**doc, "settings": {k: v for k, v in doc["settings"].items() if k != "on"} | off}))
        app.tool.calls.clear()
        assert app.call("/api/export/" + quote("Test "), {})[0] == 200
        assert "--pauses" not in next(c for c in app.tool.calls if c[0] == "cut")
    # kept whole: Export makes the filler cut alone, as in 1.1
    doc["choices"] = {"p3000": "keep"}
    (d / "report" / "pauses.json").write_text(json.dumps(doc))
    app.tool.calls.clear()
    assert app.call("/api/export/" + quote("Test "), {})[0] == 200
    assert "--pauses" not in next(c for c in app.tool.calls if c[0] == "cut")


def test_export_without_pauses_is_unchanged(app):
    _ready(app)
    assert app.call("/api/export/" + quote("Test "), {})[0] == 200
    assert "--pauses" not in next(c for c in app.tool.calls if c[0] == "cut")


def test_every_page_has_the_long_pauses_key():
    common = (SV.WEB / "common.js").read_text()
    assert '["pauses", "Long pauses"' in common
    for page in ("start.html", "review.html", "angles.html", "pauses.html"):
        assert '<script src="/web/common.js"></script>' in (SV.WEB / page).read_text()
    pz = (SV.WEB / "pauses.js").read_text()
    assert 'pageKeys("pauses")' in pz and "exportKey(" in pz

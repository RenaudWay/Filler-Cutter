import json
import shutil
import wave
from array import array
from pathlib import Path

import pytest

from fillercut import cli, fcpxml as X, roles as W, speakers as S

RATE = 16000
FIX = Path(__file__).parent / "fixtures" / "multicam.fcpxml"
needs_ffmpeg = pytest.mark.skipif(not shutil.which("ffmpeg"), reason="needs ffmpeg")


def sig(loud, length=6.0, amp=8000):
    s = array("h", [0]) * int(length * RATE)
    for i in range(len(s)):
        t = i / RATE
        a = amp if any(x <= t < y for x, y in loud) else 20
        s[i] = a if (i // 53) % 2 else -a  # ~150 Hz: voiced, like a real um (not hiss)
    return s


def wav(path, s):
    with wave.open(str(path), "wb") as w:
        w.setnchannels(1); w.setsampwidth(2); w.setframerate(RATE); w.writeframes(s.tobytes())
    return path


@pytest.fixture(autouse=True)
def own_speakers(tmp_path, monkeypatch):
    f = tmp_path / "speakers.json"
    monkeypatch.setattr(S, "FILE", f)
    return f


def W_(text, a, b, prob=1.0):
    return {"text": text, "start": a, "end": b, "prob": prob}


def test_turns_label_every_word():
    words = [W_(t, i, i + 0.5) for i, t in enumerate("So what do you think well I".split())]
    W.apply_turns(words, [{"from": 5, "who": "guest"}, {"from": 0, "who": "Host"}])
    assert [w["who"] for w in words] == ["Host"] * 5 + ["Guest"] * 2
    with pytest.raises(ValueError):
        W.apply_turns(words, [{"from": 0, "who": "Sam"}])
    with pytest.raises(ValueError):
        W.apply_turns(words, [{"from": 99, "who": "Host"}])


def test_louder_mic_wins_and_close_calls_are_unsure():
    from fillercut.gaps import HOP, frame_db
    host = frame_db(sig([(0.5, 1.5)], 3.0), RATE, HOP)
    guest = frame_db(sig([(1.8, 2.8)], 3.0), RATE, HOP)
    words = [W_("question", 0.6, 1.4), W_("answer", 1.9, 2.7)]
    W.label_from_mics(words, host, guest, HOP)
    assert [w["who"] for w in words] == ["Host", "Guest"]
    assert all(w["who_by"] == "mics" for w in words)
    both = frame_db(sig([(0.5, 2.8)], 3.0), RATE, HOP)
    w = [W_("both", 1.0, 1.4)]
    W.label_from_mics(w, both, both, HOP)
    assert w[0]["who_by"] == "mics (unsure)"


def test_fillers_and_gaps_take_the_speaker_talking():
    words = [W_("why", 0, 0.4), W_("well", 1.0, 1.3), W_("um", 1.4, 1.6)]
    words[0]["who"] = "Host"; words[1]["who"] = words[2]["who"] = "Guest"
    items = [{"start": 1.4, "end": 1.6}, {"start": 0.7, "end": 0.9, "possible_miss": True}]
    W.tag(items, words)
    assert [f["who"] for f in items] == ["Guest", "Host"]


@needs_ffmpeg
def test_mix_makes_one_wav_and_never_overwrites(tmp_path):
    h = wav(tmp_path / "Host.wav", sig([(0.5, 1.0)], 2.0))
    g = wav(tmp_path / "Guest.wav", sig([(1.2, 1.8)], 2.0))
    out = W.mix(h, g, tmp_path / "Mixed.wav")
    with wave.open(str(out)) as w:
        assert w.getnchannels() == 1 and abs(w.getnframes() / w.getframerate() - 2.0) < 0.05
    with pytest.raises(ValueError):
        W.mix(h, g, out)


@needs_ffmpeg
def test_each_person_gets_their_own_setting_and_markers_say_who(tmp_path, capsys):
    # two identical ums with 0.3 s / 0.4 s pauses (7.5 / 10 frames): the Host's
    # setting (5) cuts theirs, the Guest's (9) leaves theirs in with a marker
    loud = [(0.5, 1.7), (2.0, 2.4), (2.8, 4.1), (4.4, 4.8), (5.2, 6.5)]
    media = wav(tmp_path / "t.wav", sig(loud, 7.0))
    S.save("Host", 5); S.save("Guest", 9)
    data = {"media": str(media), "shift": 0.0, "fillers": [
        {"index": 0, "text": "um,", "start": 2.0, "end": 2.4, "needs_review": False,
         "keep": False, "who": "Host"},
        {"index": 1, "text": "um,", "start": 4.4, "end": 4.8, "needs_review": False,
         "keep": False, "who": "Guest"}]}
    f = tmp_path / "f.json"
    f.write_text(json.dumps(data))
    out = tmp_path / "o.fcpxml"
    cli.main(["cut", str(FIX), str(f), "-o", str(out), "--no-validate"])
    msg = capsys.readouterr()
    assert "1 cuts" in msg.out and "1 markers" in msg.out
    assert "(Host)" in msg.err and "(Guest)" in msg.err
    marks = [m.get("value") for m in X.load(out).iter("marker")]
    assert len(marks) == 1 and marks[0].startswith("Guest: Filler not cut: um (")

    # --guest-as uses someone else's saved settings for the Guest
    S.save("Sam", 3)
    cli.main(["cut", str(FIX), str(f), "-o", str(tmp_path / "o2.fcpxml"), "--no-validate",
              "--guest-as", "Sam"])
    msg = capsys.readouterr()
    assert "2 cuts" in msg.out and "(Guest = Sam)" in msg.err


def test_roles_command_and_who_fix(tmp_path, capsys):
    words = [W_("So", 0, 0.3), W_("um", 0.5, 0.7), W_("yes", 2, 2.3), W_("uh", 2.5, 2.7)]
    wp = tmp_path / "words.json"
    wp.write_text(json.dumps({"words": words}))
    tp = tmp_path / "turns.json"
    tp.write_text(json.dumps({"turns": [{"from": 0, "who": "Host"}, {"from": 2, "who": "Guest"}]}))
    cli.main(["roles", str(wp), "--turns", str(tp)])
    assert "Host 2, Guest 2" in capsys.readouterr().out
    saved = json.loads(wp.read_text())
    assert saved["roles"] == {"mode": "mixed"}
    assert (tmp_path / "words (before last change).json").exists()

    fj = tmp_path / "f.json"
    cli.main(["detect", str(wp), "--fps", "25", "-o", str(fj), "--csv", str(tmp_path / "f.csv"),
              "--no-gaps"])
    fl = json.loads(fj.read_text())["fillers"]
    assert [(f["text"], f["who"]) for f in fl] == [("So", "Host"), ("um", "Host"), ("uh", "Guest")]
    cli.main(["who", str(fj), "2=Guest"])
    assert json.loads(fj.read_text())["fillers"][1]["who"] == "Guest"
    with pytest.raises(SystemExit):
        cli.main(["who", str(fj), "2=Sam"])


@needs_ffmpeg
def test_review_page_has_a_slider_per_person(tmp_path):
    media = wav(tmp_path / "t.wav", sig([(0.5, 1.7), (2.0, 2.4), (2.8, 4.1)], 5.0))
    S.save("Host", 4); S.save("Guest", 7)
    data = {"media": str(media), "shift": 0.0, "fillers": [
        {"index": 0, "text": "um,", "start": 2.0, "end": 2.4, "needs_review": False,
         "keep": False, "who": "Guest", "who_unsure": True}]}
    f = tmp_path / "f.json"
    f.write_text(json.dumps(data))
    cli.main(["review", str(f), "-o", str(tmp_path / "page"), "--fps", "25"])
    page = (tmp_path / "page" / "index.html").read_text()
    assert page.count('class="s"') == 1 and 'value="7"' in page  # only the Guest has rows
    assert "<th>Who</th>" in page and "who changes" in page


@needs_ffmpeg
def test_roles_command_from_two_mics(tmp_path, capsys):
    h = wav(tmp_path / "Host.wav", sig([(0.5, 1.5)], 3.0))
    g = wav(tmp_path / "Guest.wav", sig([(1.8, 2.8)], 3.0))
    wp = tmp_path / "words.json"
    wp.write_text(json.dumps({"words": [W_("why", 0.6, 1.4), W_("because", 1.9, 2.7)]}))
    cli.main(["roles", str(wp), "--host", str(h), "--guest", str(g)])
    saved = json.loads(wp.read_text())
    assert [w["who"] for w in saved["words"]] == ["Host", "Guest"]
    assert saved["roles"]["mode"] == "separate" and saved["roles"]["host"].endswith("Host.wav")
    with pytest.raises(SystemExit):
        cli.main(["roles", str(wp)])  # neither turns nor mics


def test_overlapping_words_take_the_speaker_of_the_word_starting_there():
    words = [W_("instead.", 1.0, 2.0), W_("Right,", 1.9, 2.2)]
    words[0]["who"], words[1]["who"] = "Guest", "Host"
    assert W.who_at(words, 1.9) == "Host"

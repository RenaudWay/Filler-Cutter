import hashlib
import shutil
import wave
from fractions import Fraction
from pathlib import Path

from app import folders as F

FIXTURE = Path(__file__).parent / "fixtures" / "multicam.fcpxml"  # 30 s at 25 fps
RATE = 8000


def _wav(path, seconds, rate=RATE, width=3, channels=2):
    with wave.open(str(path), "wb") as w:
        w.setnchannels(channels)
        w.setsampwidth(width)
        w.setframerate(rate)
        n = int(round(seconds * rate))
        w.writeframes(bytes(range(256)) * (n * width * channels // 256)
                      + b"\x01" * (n * width * channels % 256))
    return path


def _folder(tmp_path, name="Interview", wavs=(("Interview.wav", 30),), project=True):
    d = tmp_path / name
    d.mkdir()
    if project:
        shutil.copy(FIXTURE, d / "Interview.fcpxml")
    for n, s in wavs:
        _wav(d / n, s)
    return d


def _kinds(check):
    return [p.kind for p in check.problems]


def test_mixed_one_wav_ok(tmp_path):
    c = F.check_folder(_folder(tmp_path), "mixed")
    assert c.problems == []
    assert c.project.name == "Interview.fcpxml"
    assert c.fps == Fraction(25)
    assert c.timeline_s == 30.0
    assert abs(c.audio_s - 30.0) < 0.01
    assert [p.name for p in c.wavs] == ["Interview.wav"]


def test_two_mics_found_by_name(tmp_path):
    d = _folder(tmp_path, wavs=(("Interview - 3-4 - All Host.wav", 30), ("Interview - 1-2 - All Guest.wav", 30)))
    c = F.check_folder(d, "two")
    assert c.problems == []
    assert c.host_wav.name == "Interview - 3-4 - All Host.wav"
    assert c.guest_wav.name == "Interview - 1-2 - All Guest.wav"


def test_two_mics_one_wav_is_mismatch(tmp_path):
    c = F.check_folder(_folder(tmp_path), "two")
    assert _kinds(c) == ["mic_mismatch"]


def test_mixed_two_wavs_is_mismatch(tmp_path):
    d = _folder(tmp_path, wavs=(("Host.wav", 30), ("Guest.wav", 30)))
    assert _kinds(F.check_folder(d, "mixed")) == ["mic_mismatch"]


def test_two_wavs_without_host_guest_names(tmp_path):
    d = _folder(tmp_path, wavs=(("a.wav", 30), ("b.wav", 30)))
    assert _kinds(F.check_folder(d, "two")) == ["no_host_guest_names"]


def test_mp3_refused(tmp_path):
    d = _folder(tmp_path, wavs=())
    (d / "Interview.mp3").write_bytes(b"ID3")
    kinds = _kinds(F.check_folder(d, "mixed"))
    assert "mp3" in kinds


def test_no_wav_and_no_project(tmp_path):
    d = _folder(tmp_path, wavs=(), project=False)
    kinds = _kinds(F.check_folder(d, "mixed"))
    assert "no_project" in kinds and "no_wav" in kinds


def test_audio_long_offers_trim(tmp_path):
    d = _folder(tmp_path, wavs=(("Interview.wav", 32),))
    c = F.check_folder(d, "mixed")
    assert _kinds(c) == ["audio_long"]
    p = c.problems[0]
    assert p.key == "trim"
    assert p.display == "⚠ AUDIO RUNS PAST THE TIMELINE"
    assert "Trim" in p.message


def test_trim_makes_exact_copies_and_keeps_originals(tmp_path):
    d = _folder(tmp_path, wavs=(("Interview - All Host.wav", 32), ("Interview - All Guest.wav", 32)))
    before = {p.name: hashlib.md5(p.read_bytes()).hexdigest() for p in d.glob("*.wav")}
    c = F.check_folder(d, "two")
    made = F.trim(c)
    assert sorted(p.name for p in made) == ["Interview - All Guest (trimmed).wav",
                                            "Interview - All Host (trimmed).wav"]
    for p in made:
        with wave.open(str(p)) as w:
            assert w.getnframes() == 30 * RATE
            assert w.getsampwidth() == 3 and w.getnchannels() == 2
    for name, h in before.items():
        assert hashlib.md5((d / name).read_bytes()).hexdigest() == h
    # the check now prefers the trimmed copies, and the warning is gone
    c2 = F.check_folder(d, "two")
    assert c2.problems == []
    assert c2.host_wav.name == "Interview - All Host (trimmed).wav"
    # trimming again never overwrites
    assert F.trim(c2) == []


def test_app_made_wavs_are_not_counted(tmp_path):
    d = _folder(tmp_path, wavs=(("Host.wav", 30), ("Guest.wav", 30), ("Interview (mixed).wav", 30)))
    c = F.check_folder(d, "two")
    assert c.problems == []
    assert sorted(p.name for p in c.wavs) == ["Guest.wav", "Host.wav"]


def test_folder_with_trailing_space(tmp_path):
    d = _folder(tmp_path, name="Test ")
    c = F.check_folder(d, "mixed")
    assert c.problems == []
    assert c.project.parent.name == "Test "


def test_no_mic_answer_reports_lengths_only(tmp_path):
    d = _folder(tmp_path, wavs=(("Host.wav", 30), ("Guest.wav", 30)))
    c = F.check_folder(d, None)
    assert c.problems == []
    assert c.timeline_s == 30.0 and abs(c.audio_s - 30) < 0.01


def test_our_own_outputs_are_not_the_project(tmp_path):
    d = _folder(tmp_path)
    shutil.copy(FIXTURE, d / "Interview (fillers cut v1).fcpxml")
    c = F.check_folder(d, "mixed")
    assert c.problems == [] and c.project.name == "Interview.fcpxml"


def test_gaps_only_storyline(tmp_path):
    d = _folder(tmp_path, project=False)
    text = FIXTURE.read_text()
    start = text.index("<spine>") + len("<spine>")
    end = text.index("</spine>")
    (d / "Interview.fcpxml").write_text(text[:start] + '<gap name="Gap" offset="0s" duration="30s"/>' + text[end:])
    assert _kinds(F.check_folder(d, "mixed")) == ["gaps_only"]


def test_as_dict_is_json_ready(tmp_path):
    import json
    c = F.check_folder(_folder(tmp_path, wavs=(("Interview.wav", 32),)), "mixed")
    d = json.loads(json.dumps(F.as_dict(c)))
    assert d["problems"][0]["key"] == "trim"
    assert d["fps"] == 25 and d["timeline_s"] == 30.0


def test_timeline_is_the_storyline_not_the_project_length(tmp_path):
    # test 3: a logo clip connected above ran to 56:23, so the project (and FCP's WAV
    # export) was 56:23 while the storyline ended at 10:07
    d = _folder(tmp_path, wavs=(("Interview.wav", 40),), project=False)
    (d / "Interview.fcpxml").write_text(FIXTURE.read_text().replace(
        '<sequence format="r1" duration="30s"', '<sequence format="r1" duration="40s"'))
    c = F.check_folder(d, "mixed")
    assert c.timeline_s == 30.0
    assert [p.kind for p in c.problems] == ["audio_long"]
    made = F.trim(c)
    with wave.open(str(made[0])) as w:
        assert w.getnframes() == 30 * RATE


# ---------- the people's names come from the WAV names (16 Dec) ----------

def test_wav_name_is_the_role_name_from_the_export():
    assert F.wav_person(Path("Way 2 - 3-4 - All Host.wav")) == "Host"
    assert F.wav_person(Path("Podcast 4 - 1-2 - All Guest.wav")) == "Guest"
    assert F.wav_person(Path("Interview - Guest Lise.wav")) == "Guest Lise"
    assert F.wav_person(Path("Host.wav")) == "Host"


def test_two_mics_check_gives_the_names_from_the_wavs(tmp_path):
    d = _folder(tmp_path, wavs=(("Interview - 3-4 - All Host.wav", 30), ("Interview - 1-2 - All Guest.wav", 30)))
    c = F.as_dict(F.check_folder(d, "two"))
    assert (c["host_name"], c["guest_name"]) == ("Host", "Guest")
    m = F.as_dict(F.check_folder(_folder(tmp_path, name="M"), "mixed"))
    assert m["host_name"] is None and m["guest_name"] is None

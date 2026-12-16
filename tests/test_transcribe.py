import sys
import types

from fillercut import transcribe as T


def test_words_roundtrip(tmp_path):
    words = [{"text": "Um,", "start": 0.5, "end": 0.8, "prob": 0.9},
             {"text": "hello", "start": 0.9, "end": 1.2, "prob": 0.99}]
    p = tmp_path / "w.json"
    T.save_words(words, p)
    assert T.load_words(p) == words


def test_transcribe_maps_segments(monkeypatch):
    calls = {}

    class FakeWord:
        def __init__(self, word, start, end, probability):
            self.word, self.start, self.end, self.probability = word, start, end, probability

    class FakeSeg:
        words = [FakeWord(" Um,", 0.5, 0.8, 0.7), FakeWord(" okay", 0.9, 1.1, 0.95)]

    class FakeModel:
        def __init__(self, name, **kw):
            calls["model"] = name

        def transcribe(self, path, **kw):
            calls["kw"] = kw
            return iter([FakeSeg()]), None

    fake = types.ModuleType("faster_whisper")
    fake.WhisperModel = FakeModel
    monkeypatch.setitem(sys.modules, "faster_whisper", fake)

    out = T.transcribe("audio.wav", model="small")
    assert out == [{"text": "Um,", "start": 0.5, "end": 0.8, "prob": 0.7},
                   {"text": "okay", "start": 0.9, "end": 1.1, "prob": 0.95}]
    assert calls["model"] == "small"
    assert calls["kw"]["word_timestamps"] is True
    assert calls["kw"]["initial_prompt"] == T.FILLER_PROMPT
    assert calls["kw"]["vad_filter"] is False


def test_hotwords_prime_every_window(monkeypatch):
    seen = {}

    class FakeModel:
        def __init__(self, *a, **k):
            pass

        def transcribe(self, path, **kw):
            seen.update(kw)
            return iter([]), None

    fake = types.ModuleType("faster_whisper")
    fake.WhisperModel = FakeModel
    monkeypatch.setitem(sys.modules, "faster_whisper", fake)
    T.transcribe("a.wav")
    assert set(seen) == {"language", "word_timestamps", "initial_prompt", "hotwords",
                         "vad_filter", "condition_on_previous_text"}
    assert "um" in seen["hotwords"].lower()
    assert "Umm" not in T.FILLER_PROMPT


def _w(t, s, e):
    return {"text": t, "start": s, "end": e, "prob": 0.9}


def test_find_holes_gap_and_stretched_word():
    words = [_w("my", 0.0, 0.2), _w("life.", 0.2, 0.5), _w("-hmm.", 0.5, 30.0),
             _w("I", 30.1, 30.2), _w("mean", 34.0, 34.3)]
    holes = T.find_holes(words, total=40.0)
    assert (0.5, 30.0, 2) in holes            # stretched word
    assert (30.2, 34.0, None) in holes        # gap of 3.8 s
    assert (34.3, 40.0, None) in holes        # end of the audio
    assert len(holes) == 3                    # no duplicate gap after the stretched word


def test_find_holes_none_in_normal_speech():
    words = [_w("a", 0, 0.3), _w("b", 0.5, 0.8), _w("c", 2.0, 2.4)]
    assert T.find_holes(words, total=3.0) == []


def test_splice_replaces_stretched_word_and_skips_edges():
    words = [_w("life.", 0.2, 0.5), _w("-hmm.", 0.5, 30.0), _w("I", 30.1, 30.2)]
    new = [_w("life", 0.2, 0.45), _w("where", 0.6, 0.8), _w("passion", 20.0, 20.5)]
    out, n = T.splice(words, [((0.5, 30.0, 1), new)])
    texts = [w["text"] for w in out]
    assert texts == ["life.", "where", "passion", "I"]
    assert n == 2 and all(w.get("filled") for w in out[1:3])


def test_splice_keeps_stretched_word_when_nothing_found():
    words = [_w("x", 0, 0.2), _w("-hmm.", 0.5, 30.0)]
    out, n = T.splice(words, [((0.5, 30.0, 1), [])])
    assert [w["text"] for w in out] == ["x", "-hmm."] and n == 0


def test_splice_gap_keeps_only_words_inside():
    words = [_w("a", 0, 1.0), _w("b", 5.0, 5.3)]
    new = [_w("a", 0.5, 0.9), _w("new", 2.0, 2.4), _w("b", 5.0, 5.3)]
    out, n = T.splice(words, [((1.0, 5.0, None), new)])
    assert [w["text"] for w in out] == ["a", "new", "b"] and n == 1


def test_splice_drops_repeat_at_hole_edge():
    # test 3, 5:42: the hole's transcript ends "I mean," and so do the words after it
    words = [_w("life.", 0.2, 0.5), _w("-hmm.", 0.5, 30.0), _w("I", 30.1, 30.15),
             _w("mean,", 30.15, 30.3), _w("not", 30.3, 30.5)]
    new = [_w("kind", 28.0, 28.3), _w("of,", 28.3, 28.6), _w("I", 29.4, 29.5), _w("mean,", 29.9, 30.0)]
    out, n = T.splice(words, [((0.5, 30.1, 1), new)])
    assert [w["text"] for w in out] == ["life.", "kind", "of,", "I", "mean,", "not"] and n == 2


def test_splice_keeps_real_repeat_far_away():
    # test 3, 4:18: "Yeah, but" said twice, 7 s apart: both stay
    words = [_w("Yeah,", 0.0, 0.3), _w("but", 0.5, 0.6), _w("it", 1.0, 7.0), _w("was", 7.1, 7.3)]
    new = [_w("so", 1.5, 1.7), _w("Yeah,", 6.0, 6.3), _w("but", 6.5, 6.7)]
    out, n = T.splice(words, [((1.0, 7.0, 2), new)])
    assert [w["text"] for w in out] == ["Yeah,", "but", "so", "Yeah,", "but", "was"]

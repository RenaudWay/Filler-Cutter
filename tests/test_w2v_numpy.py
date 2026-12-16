"""The word-timing model run with numpy (for the Mac app, no PyTorch) must give
the same letter scores as the PyTorch model it replaces."""
import glob
import os

import numpy as np
import pytest

SNAP = glob.glob(os.path.expanduser(
    "~/.cache/huggingface/hub/models--facebook--wav2vec2-base-960h/snapshots/*/model.safetensors"))
WAV = os.path.expanduser("~/Movies/Filler Cutter Files/Way 2/Way 2 (mixed).wav")
pytestmark = pytest.mark.skipif(not SNAP or not os.path.exists(WAV),
                                reason="needs the word-timing model and the Way 2 audio on this Mac")


def _clip(start, secs):
    from fillercut.refine import read_pcm
    pcm, _ = read_pcm(WAV, rate=16000)
    a = np.frombuffer(pcm.tobytes(), dtype=np.int16).astype(np.float32) / 32768.0
    return a[int(start * 16000):int((start + secs) * 16000)]


def test_numpy_model_matches_pytorch_letter_scores(tmp_path):
    from fillercut import align, w2v_numpy
    w2v_numpy.fold(SNAP[0], tmp_path / "w2v.npz")
    np_model = w2v_numpy.Wav2Vec2(tmp_path / "w2v.npz")
    for start, secs in ((60, 8.0), (150, 26.2)):
        audio = _clip(start, secs)
        ref = align.emissions(audio)                    # PyTorch, as the app runs today
        got = w2v_numpy.log_probs(np_model, audio)
        assert got.shape == ref.shape
        # PyTorch float32 itself is up to ~0.005 from the exact (float64) answer; numpy is closer
        assert np.abs(got - ref).max() < 1e-2
        assert (got.argmax(1) == ref.argmax(1)).mean() > 0.999


def test_align_uses_the_numpy_model_when_the_mac_app_points_to_it(tmp_path, monkeypatch):
    import json
    from fillercut import align, w2v_numpy
    w2v_numpy.fold(SNAP[0], tmp_path / "w2v.npz")
    vocab = json.loads(open(os.path.join(os.path.dirname(SNAP[0]), "vocab.json")).read())
    (tmp_path / "vocab.json").write_text(json.dumps(vocab))
    monkeypatch.setenv("FILLERCUT_W2V", str(tmp_path / "w2v.npz"))
    monkeypatch.setattr(align, "_model", None)
    audio = _clip(60, 4.0)
    got = align.emissions(audio)
    assert isinstance(align._load()[1], w2v_numpy.Wav2Vec2)
    assert align._load()[2]["|"] == vocab["|"]
    assert np.array_equal(got, w2v_numpy.log_probs(align._load()[1], audio))
    monkeypatch.setattr(align, "_model", None)

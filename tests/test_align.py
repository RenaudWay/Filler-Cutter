import numpy as np

from fillercut import align as A


def test_letters():
    assert A.letters("Um,") == "UM" and A.letters("påvirker") == "PAAVIRKER" and A.letters("20") == ""


def test_ctc_align_places_tokens_where_they_are_heard():
    # vocab: 0 blank, 1 'U', 2 'M'; 10 frames: blank x3, U x2, M x2, blank x3
    T, V = 10, 3
    em = np.full((T, V), np.log(0.05))
    for t, k in enumerate([0, 0, 0, 1, 1, 2, 2, 0, 0, 0]):
        em[t, k] = np.log(0.9)
    spans = A.ctc_align(em, [1, 2], blank=0)
    assert spans == [(3, 4), (5, 6)]
    # repeated letters need a blank between them
    em2 = np.full((6, V), np.log(0.05))
    for t, k in enumerate([1, 1, 0, 1, 0, 0]):
        em2[t, k] = np.log(0.9)
    assert A.ctc_align(em2, [1, 1], blank=0) == [(0, 1), (3, 3)]
    assert A.ctc_align(em2[:1], [1, 1], blank=0) is None


def test_chunks_break_at_long_gaps():
    w = [{"start": t, "end": t + 0.3} for t in (0, 1, 2, 9, 10)]
    assert A.chunks(w) == [[0, 1, 2], [3, 4]]

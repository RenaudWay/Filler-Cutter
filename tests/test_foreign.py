from fillercut import foreign as Fo, falsestarts as FS


def W(text, t):
    return {"text": text, "start": t, "end": t + 0.3, "prob": 1.0}


def words(line):
    return [W(x, i * 0.4) for i, x in enumerate(line.split())]


def test_finds_danish_chat_and_not_english():
    w = words("really touched. Yes. Skal vi prøve at køre den forfra? Ja, fordi jeg synes, "
              "du siger, det påvirker dig rigtig meget. Yeah. You know, the lack")
    (a, b), = Fo.find_spans(w)
    assert w[a]["text"] == "Skal" and w[b]["text"] == "meget."
    # everyday English with a few look-alike words is not flagged
    assert Fo.find_spans(words("So we went to the den and men said ja, okay")) == []


def test_rows_start_cut_on_keep_wayne_choice_and_survive_new_picks():
    w = words("so the lack Skal vi prøve at køre den forfra? Yeah. You know, the, the lack of")
    data = {"fillers": []}
    (row,) = Fo.add(data, w)
    assert row["approved"] is True and row["kind"] == "foreign" and row["restart_text"] == "Yeah."
    row["approved"] = False  # Wayne unticks it
    (row2,) = Fo.add(data, w)
    assert row2["approved"] is False
    FS.add_picks(data, w, [{"from": 14, "to": 15, "restart": 16}])  # Claude's false starts
    kinds = sorted(f.get("kind", "pick") for f in data["fillers"])
    assert kinds == ["foreign", "pick"]
    assert FS.label({"kind": "foreign", "text": "Skal vi"}).startswith("Danish (not cut)")


def test_long_untranscribed_talking_is_flagged_but_silence_is_not():
    from array import array
    from fillercut import clearance as C
    rate = 16000
    s = array("h", [0]) * (rate * 12)
    for i in range(len(s)):
        t = i / rate
        loud = 0.5 <= t < 1.5 or 2.0 <= t < 6.0 or 9.0 <= t < 10.0  # 2-6 s: talk, no words
        a = 8000 if loud else 20
        s[i] = a if (i // 53) % 2 else -a
    audio = C.Audio(s, rate)
    w = [W("so", 0.5), W("then", 1.0), W("okay", 9.0), W("right", 9.5)]
    w[1]["end"] = 1.5
    (i, a, b), = Fo.untranscribed(w, audio)  # 1.5-9.0: 4 s of talk in 7.5 s
    assert i == 2
    quiet = [W("so", 0.5), W("then", 1.0)] + [W("okay", 9.0)]
    quiet[1]["end"] = 1.5
    data = {"fillers": []}
    rows = Fo.add(data, w, spans=[], audio=audio)
    assert rows[0]["gap"] and rows[0]["approved"] and rows[0]["restart_text"] == "okay"


def test_hand_cut_for_a_false_start_with_no_clean_pauses():
    from array import array
    from fillercut import clearance as C, falsestarts as FS
    rate = 16000
    s = array("h", [0]) * (rate * 6)
    for i in range(len(s)):
        t = i / rate
        loud = 0.5 <= t < 1.9 or 2.0 <= t < 5.5  # one short pause at 1.9-2.0
        a = 8000 if loud else 20
        s[i] = a if (i // 53) % 2 else -a
    audio = C.Audio(s, rate)
    fs = {"start": 2.1, "end": 3.0, "restart_start": 4.0}
    a, b = FS.forced_cut(fs, audio, 25)
    assert 1.9 <= a <= 2.0 and abs(b - 4.0) < 0.05

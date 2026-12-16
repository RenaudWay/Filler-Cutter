"""Not English: stretches where the speakers chat in Danish.

An interview may be in English while the speakers sometimes talk Danish off the
record ("Skal vi prøve at køre den forfra?"). These stretches are found from
the transcript (Danish letters and common Danish words that aren't English
words), and become rows that cut like a false start: from just before the
Danish starts to just before the English restarts. Wayne's choice (27 Nov):
they start with Cut on; he unticks any he wants to keep.
"""
from .detect import norm

# Common Danish words that are not also everyday English words.
DANISH = {
    "og", "jeg", "ikke", "hvad", "hvordan", "hvorfor", "hvem", "hvor", "hedder", "skal",
    "vil", "kan", "kunne", "skulle", "ville", "har", "havde", "være", "været", "blev",
    "bliver", "gør", "gøre", "sige", "siger", "sagde", "synes", "tror", "ved", "vide",
    "prøve", "prøv", "køre", "forfra", "igen", "fordi", "så", "også", "meget", "rigtig",
    "godt", "lige", "bare", "nu", "lidt", "måske", "altså", "jo", "nok", "nej", "ja",
    "tak", "du", "dig", "din", "dit", "jer", "vi", "os", "mig", "min", "mit", "hun",
    "han", "hende", "ham", "de", "dem", "det", "der", "den", "et", "en", "til", "af",
    "fra", "med", "om", "på", "hos", "efter", "eller", "men", "når", "hvis", "noget",
    "nogen", "alle", "andre", "sådan", "selv", "påvirker", "berørt", "undskyld", "okay",
}
# Short words that are also English (or fillers): Danish only next to clearly Danish words.
WEAK = {"de", "den", "det", "der", "et", "en", "men", "han", "hun", "du", "vi", "ja",
        "nu", "så", "om", "til", "af", "fra", "med", "okay", "ved", "kan", "har"}
MAX_GAP = 1  # English-looking words allowed inside a Danish stretch


def is_danish(text):
    t = text.lower()
    return any(c in t for c in "æøå") or norm(text) in DANISH


def strong(text):
    t = text.lower()
    return any(c in t for c in "æøå") or (norm(text) in DANISH and norm(text) not in WEAK)


def find_spans(words, min_strong=2):
    """[(first, last)] word numbers of Danish stretches with at least
    `min_strong` clearly Danish words."""
    spans, i, n = [], 0, len(words)
    while i < n:
        if not strong(words[i]["text"]):
            i += 1
            continue
        a = b = i
        # grow backwards over weak Danish words ("Skal vi", "det er")
        while a > 0 and is_danish(words[a - 1]["text"]):
            a -= 1
        j, gap = i + 1, 0
        while j < n:
            if is_danish(words[j]["text"]):
                b, gap = j, 0
            else:
                gap += 1
                if gap > MAX_GAP:
                    break
            j += 1
        k = sum(strong(w["text"]) for w in words[a:b + 1])
        if k >= min_strong:
            spans.append((a, b))
        i = b + 1
    return spans


MIN_SILENT_GAP = 3.0  # seconds with no transcribed word
MIN_TALK = 0.5        # share of such a gap that must be sound (talking, not silence)


def untranscribed(words, audio, min_gap=MIN_SILENT_GAP, min_talk=MIN_TALK):
    """[(i, start, end)]: long stretches of talking where Whisper wrote nothing,
    between word i-1 and word i. Whisper (set to English) often skips Danish
    chat altogether (test 2, 3:43-4:00), so these are flagged as possible chat."""
    out = []
    for i in range(1, len(words)):
        a, b = float(words[i - 1]["end"]), float(words[i]["start"])
        if b - a < min_gap:
            continue
        talk = sum(max(0.0, min(b, y) - max(a, x)) for x, y in audio.sound)
        if talk >= min_talk * (b - a):
            out.append((i, a, b))
    return out


def add(data, words, spans=None, why="Danish chat: not part of the podcast", audio=None):
    """Add (or replace) the Not-English rows in a report. They are kept as
    false starts of kind "foreign", approved (cut on) by default; a row Wayne
    unticked before keeps his choice."""
    spans = find_spans(words) if spans is None else spans
    old = {(f["from"], f["to"]): f for f in data["fillers"]
           if f.get("type") == "false_start" and f.get("kind") == "foreign"}
    keep = [f for f in data["fillers"]
            if not (f.get("type") == "false_start" and f.get("kind") == "foreign")]
    new = []
    for a, b in spans:
        k = b + 1
        if k >= len(words):
            continue  # nothing after it to join to
        text = " ".join(w["text"] for w in words[a:b + 1])
        before = " ".join(w["text"] for w in words[max(0, a - 5):a])
        after = " ".join(w["text"] for w in words[k:k + 6])
        prev = old.get((a, b), {})
        e = {
            "type": "false_start", "kind": "foreign",
            "from": a, "to": b, "restart": k,
            "text": text, "restart_text": words[k]["text"],
            "start": float(words[a]["start"]), "end": float(words[b]["end"]),
            "restart_start": float(words[k]["start"]),
            "why": why,
            "approved": bool(prev.get("approved", True)),
            "needs_review": False, "keep": False,
            "context": f"{before} [{text}] {after}".strip(),
        }
        if "who" in words[a]:
            e["who"] = words[a]["who"]
        new.append(e)
    for i, a, b in (untranscribed(words, audio) if audio is not None else []):
        key = (i, i - 1)
        prev = old.get(key, {})
        before = " ".join(w["text"] for w in words[max(0, i - 5):i])
        after = " ".join(w["text"] for w in words[i:i + 6])
        text = f"(talking, no words written: {b - a:.0f} s)"
        e = {
            "type": "false_start", "kind": "foreign", "gap": True,
            "from": i, "to": i - 1, "restart": i,
            "text": text, "restart_text": words[i]["text"],
            "start": round(a, 3), "end": round(b, 3), "restart_start": float(words[i]["start"]),
            "why": "Possibly Danish: Whisper wrote nothing here, but someone is talking. Listen first.",
            "approved": bool(prev.get("approved", True)),
            "needs_review": False, "keep": False,
            "context": f"{before} [{text}] {after}".strip(),
        }
        if "who" in words[i - 1]:
            e["who"] = words[i - 1]["who"]
        new.append(e)
    allf = sorted(keep + new, key=lambda f: float(f["start"]))
    for n, f in enumerate(allf):
        f["index"] = n
    data["fillers"] = allf
    return new

"""fillercut command line: transcribe -> detect -> cut."""
import argparse
import sys
from fractions import Fraction
from pathlib import Path

from . import detect as D
from . import fcpxml as X
from . import clearance as C
from . import falsestarts as FS
from . import gaps as G
from . import speakers as S
from . import refine as R
from . import roles as W
from .timing import cut_ranges
from .transcribe import load_media, load_words, save_words, transcribe


def _fail(e):
    sys.exit(f"error: {e}")


def _list(s):
    return [x.strip() for x in s.split(",") if x.strip()]


def cmd_transcribe(a):
    words = transcribe(a.media, model=a.model, language=a.language,
                       cpu_threads=a.threads)
    if a.fill:
        words = _fill(words, a.media, a)
    save_words(words, a.output, media=a.media)
    print(f"{len(words)} words -> {a.output}")


def _fill(words, media, a):
    """Transcribe holes again (stretches Whisper skipped) and splice the words in."""
    from .transcribe import fill_holes, load_audio
    words, holes, n = fill_holes(
        words, load_audio(media), model=a.model, language=a.language, cpu_threads=a.threads,
        progress=lambda i, k: print(f"\rfilling hole {i}/{k}", end="", file=sys.stderr))
    if holes:
        print(file=sys.stderr)
    for h0, h1, d in holes:
        kind = "stretched word" if d is not None else "gap"
        print(f"hole {int(h0 // 60)}:{h0 % 60:05.2f}-{int(h1 // 60)}:{h1 % 60:05.2f} ({kind})")
    print(f"{len(holes)} hole(s) transcribed again, {n} word(s) added")
    return words


def cmd_fill(a):
    """Fill holes in an existing (not yet aligned) transcript."""
    import json, shutil
    p = Path(a.words)
    data = json.loads(p.read_text())
    if any(w.get("aligned") is not None for w in data["words"]):
        sys.exit("already aligned: fill the copy 'words (Whisper times).json' first, then align again")
    media = a.audio or data.get("media")
    if not media or not Path(media).exists():
        sys.exit("fill needs the timeline audio: pass --audio Project.wav")
    keep = p.with_name(p.stem + " (before fill).json")
    if not keep.exists():
        shutil.copy2(p, keep)
    data["words"] = _fill(data["words"], media, a)
    p.write_text(json.dumps(data, indent=1))
    print(f"{len(data['words'])} words -> {p} (unfilled copy: {keep.name})")


def cmd_align(a):
    """Line each transcribed word up with the audio (forced alignment)."""
    import json, shutil
    from . import align as A
    from .transcribe import load_audio
    p = Path(a.words)
    data = json.loads(p.read_text())
    if any(w.get("aligned") is not None for w in data["words"]) and not a.again:
        sys.exit("already aligned (pass --again to redo from Whisper's times)")
    if a.again:
        for w in data["words"]:
            if "whisper_start" in w:
                w["start"], w["end"] = w["whisper_start"], w["whisper_end"]
    media = a.audio or data.get("media")
    if not media or not Path(media).exists():
        sys.exit("align needs the timeline audio: pass --audio Project.wav")
    keep = p.with_name(p.stem + " (Whisper times).json")
    if not keep.exists():
        shutil.copy2(p, keep)
    words = A.align(data["words"], load_audio(media),
                    progress=lambda i, n: print(f"\raligning {i}/{n}", end="", file=sys.stderr))
    print(file=sys.stderr)
    data["words"] = words
    data["aligned_with"] = A.MODEL
    p.write_text(json.dumps(data, indent=1))
    n = sum(w["aligned"] for w in words)
    moved = [abs(w["start"] - w["whisper_start"]) for w in words if w["aligned"]]
    moved.sort()
    print(f"aligned {n} of {len(words)} words -> {p} (Whisper's times kept in {keep.name}); "
          f"median move {moved[len(moved) // 2]:.2f} s, largest {moved[-1]:.2f} s")


def retime(data, words, aud=None):
    """Move a report's rows onto aligned word times, keeping every decision.
    Rows are matched to words by Whisper's original start time (fillers) or by
    word number (false starts, Danish). Returns how many rows moved."""
    by_start = {round(float(w.get("whisper_start", w["start"])), 3): i for i, w in enumerate(words)}
    moved = 0
    for f in data["fillers"]:
        if f.get("type") == "false_start":
            i, j, k = f["from"], f["to"], f["restart"]
            if f.get("gap"):
                f["start"], f["end"] = float(words[k - 1]["end"]), float(words[k]["start"])
            else:
                f["start"], f["end"] = float(words[i]["start"]), float(words[j]["end"])
            f["restart_start"] = float(words[k]["start"])
            moved += 1
            continue
        if f.get("possible_miss"):
            continue  # found in the audio itself, not from Whisper's times
        key = round(float(f.get("whisper_start", f["start"])), 3)
        i = by_start.get(key)
        if i is None:
            continue
        n = len(f["text"].split())
        last = words[min(i + n - 1, len(words) - 1)]
        f.setdefault("whisper_start", f["start"])
        f.setdefault("whisper_end", f["end"])
        f["start"], f["end"] = float(words[i]["start"]), float(last["end"])
        f["prev_end"] = float(words[i - 1]["end"]) if i > 0 else None
        f["next_start"] = float(words[i + n]["start"]) if i + n < len(words) else None
        moved += 1
    if aud is not None:
        data["shift"] = round(C.estimate_shift(words, aud), 3)
    return moved


def cmd_retime(a):
    import json
    data = json.loads(Path(a.fillers).read_text())
    words = _words(a.fillers)
    if words is None or not any(w.get("aligned") for w in words):
        sys.exit("run `align` on words.json first")
    aud = None
    media = data.get("media")
    if media and Path(media).exists():
        samples, rate = R.read_pcm(media)
        aud = C.Audio(samples, rate)
    n = retime(data, words, aud)
    _rewrite(a.fillers, data)
    print(f"moved {n} rows onto aligned times; offset now {data.get('shift', 0):+.3f} s -> {a.fillers}")


def cmd_held(a):
    """Add rows for words held as an "er" (an "a" lasting 0.45 s or more)."""
    import json
    data = json.loads(Path(a.fillers).read_text())
    words = _words(a.fillers)
    if words is None or not any(w.get("aligned") for w in words):
        sys.exit("needs aligned words: run `align` first")
    samples, rate = R.read_pcm(data["media"])
    aud = C.Audio(samples, rate)
    have = {round(float(f.get("whisper_start", f["start"])), 3) for f in data["fillers"]}
    new = [h for h in C.held_words(words, aud, data.get("shift", 0.0))
           if round(float(h["whisper_start"]), 3) not in have]
    allf = sorted(data["fillers"] + new, key=lambda f: float(f["start"]))
    for n, f in enumerate(allf):
        f["index"] = n
    data["fillers"] = allf
    _rewrite(a.fillers, data)
    for h in new:
        print(f"#{h['index'] + 1}: held '{h['text']}' {h['held']} s | {h['context']}")
    print(f"{len(new)} held word(s) added as fillers -> {a.fillers}")


def cmd_detect(a):
    tc_start, df = 0, False
    if a.fcpxml:
        tree = X.load(a.fcpxml)
        try:
            X.check_spine(tree)
        except ValueError as e:
            _fail(e)
        info = X.sequence_info(tree)
        fps, tc_start, df = 1 / info["frame"], info["tc_start"], info["drop_frame"]
    elif a.fps:
        fps = Fraction(a.fps)
    else:
        sys.exit("detect needs --fcpxml PROJECT or --fps N for timecodes")
    words = load_words(a.words)
    fillers = D.detect(words, _list(a.words_list), _list(a.ambiguous))
    media = a.audio or load_media(a.words)
    misses, extra = [], {}
    if media and Path(media).exists():
        samples, rate = R.read_pcm(media)
        # how late Whisper's word starts run in this file, for clear-break checks
        aud = C.Audio(samples, rate)
        shift = extra["shift"] = round(C.estimate_shift(words, aud), 3)
        extra["words"] = str(Path(a.words).resolve())
        if a.gaps:
            misses = G.find_gaps(words, samples, rate, shift=shift)
            sounds = [m["sound"] for m in (C.measure(f, aud, fps, shift) for f in fillers)
                      if m["sound"]]
            misses = G.drop_known(misses, sounds)
            fillers = G.merge(fillers, misses)
    elif a.gaps:
        print("note: no timeline audio found, so no check for missed fillers "
              "(pass --audio Project.wav)", file=sys.stderr)
    info = _roles_info(a.words)
    if any("who" in w for w in words):
        mics = None
        if info.get("mode") == "separate":
            mics = W.mic_levels(info["host"], info["guest"])
        W.tag(fillers, words, mics)
        extra["roles"] = info
        n = {r: sum(f.get("who") == r for f in fillers) for r in W.ROLES}
        print(f"Host: {n['Host']} rows, Guest: {n['Guest']} rows", file=sys.stderr)
    D.write_report(fillers, a.csv, a.output, fps, tc_start, df, media=media, extra=extra)
    review = sum(f["needs_review"] and not f.get("possible_miss") for f in fillers)
    print(f"{len(fillers) - len(misses)} fillers found ({review} need review), "
          f"{len(misses)} possible missed fillers to check by ear -> {a.csv}, {a.output}")


def _shift(fillers_path, aud):
    """The report's saved offset; older reports: estimate it from words.json."""
    shift = D.load_extra(fillers_path, "shift")
    if shift is not None:
        return shift
    words = D.load_extra(fillers_path, "words") or str(Path(fillers_path).with_name("words.json"))
    if Path(words).exists():
        return C.estimate_shift(load_words(words), aud)
    return 0.0


def _words(fillers_path):
    """The transcript the report came from, or None."""
    words = D.load_extra(fillers_path, "words") or str(Path(fillers_path).with_name("words.json"))
    return load_words(words) if Path(words).exists() else None


def _roles_info(words_path):
    import json
    return json.loads(Path(words_path).read_text()).get("roles", {})


def _settings(a):
    """who -> (min_clear, likely_ums), from the command line, else speakers.json.
    Host and Guest use the settings saved under those names, unless --host-as /
    --guest-as name someone else (e.g. --guest-as Sam)."""
    names = {"Host": getattr(a, "host_as", None) or "Host",
             "Guest": getattr(a, "guest_as", None) or "Guest",
             None: a.speaker}

    def get(who):
        name = names.get(who, a.speaker)
        mc = a.min_clear if a.min_clear is not None else S.min_clear(name)
        lk = a.likely_ums if a.likely_ums is not None else S.likely_ums(name)
        return mc, lk
    return get, names


def _who(f):
    return f.get("who")


def cmd_roles(a):
    import json
    p = Path(a.words)
    data = json.loads(p.read_text())
    words = data["words"]
    if bool(a.turns) == bool(a.host or a.guest):
        sys.exit("give either --turns TURNS.json (mixed mic) or --host H.wav --guest G.wav")
    try:
        if a.turns:
            t = json.loads(Path(a.turns).read_text())
            W.apply_turns(words, t["turns"] if isinstance(t, dict) else t)
            data["roles"] = {"mode": "mixed"}
        else:
            if not (a.host and a.guest):
                sys.exit("separate mics need both --host and --guest")
            host_db, guest_db, hop = W.mic_levels(a.host, a.guest)
            shift = 0.0
            media = data.get("media")
            if media and Path(media).exists():
                samples, rate = R.read_pcm(media)
                shift = C.estimate_shift(words, C.Audio(samples, rate))
            W.label_from_mics(words, host_db, guest_db, hop, shift)
            data["roles"] = {"mode": "separate", "host": str(Path(a.host).resolve()),
                             "guest": str(Path(a.guest).resolve())}
    except ValueError as e:
        _fail(e)
    _rewrite(p, data)
    n = {r: sum(w.get("who") == r for w in words) for r in W.ROLES}
    unsure = sum(w.get("who_by") == "mics (unsure)" for w in words)
    print(f"labelled {len(words)} words: Host {n['Host']}, Guest {n['Guest']}"
          + (f" ({unsure} unsure: both mics about as loud)" if unsure else "")
          + f" -> {p}")


def cmd_mix(a):
    try:
        out = W.mix(a.host, a.guest, a.output)
    except ValueError as e:
        _fail(e)
    print(f"mixed Host + Guest -> {out}")


def cmd_who(a):
    import json
    data = json.loads(Path(a.fillers).read_text())
    rows = {f["index"] + 1: f for f in data["fillers"]}
    for item in a.changes:
        try:
            n, who = item.split("=")
            rows[int(n)]["who"] = W.role(who)
            rows[int(n)].pop("who_unsure", None)
        except (ValueError, KeyError):
            sys.exit(f"can't read '{item}': use row=Host or row=Guest, e.g. 12=Guest")
    _rewrite(a.fillers, data)
    print(f"changed {len(a.changes)} row(s) in {a.fillers}")


def cmd_force(a):
    """Wayne's Cut buttons, by row number: `numbers` are cut even without a clean
    break ("force": true); --skip rows are never cut, even when the tool would cut
    them itself ("force": false); --undo puts rows back to automatic. With --only,
    these lists replace all earlier choices."""
    import json
    data = json.loads(Path(a.fillers).read_text())
    rows = {f["index"] + 1: f for f in data["fillers"]}
    bad = (set(a.numbers) | set(a.skip)) - set(rows)
    if bad:
        sys.exit(f"not filler rows: {sorted(bad)}")
    if set(a.numbers) & set(a.skip):
        sys.exit(f"rows both cut and skipped: {sorted(set(a.numbers) & set(a.skip))}")
    for n, f in rows.items():
        if a.only:
            f.pop("force", None)
        if n in a.numbers:
            f.pop("force", None) if a.undo else f.__setitem__("force", True)
        elif n in a.skip:
            f["force"] = False
    _rewrite(a.fillers, data)
    on = sorted(n for n, f in rows.items() if f.get("force") is True)
    off = sorted(n for n, f in rows.items() if f.get("force") is False)
    print(f"cut (your choice): {on or 'none'}; don't cut: {off or 'none'}")


def cmd_cut(a):
    if Path(a.output).resolve() == Path(a.project).resolve():
        sys.exit("Refusing to overwrite the input project; choose another -o path.")
    tree = X.load(a.project)
    info = X.sequence_info(tree)
    fillers = D.load_fillers(a.fillers)
    starts = [f for f in fillers if f.get("type") == "false_start"]
    fillers = [f for f in fillers if f.get("type") != "false_start"]
    # possible missed fillers are only cut once someone has listened and
    # marked them reviewed, never via --include-unreviewed
    unheard = [f for f in fillers if f.get("possible_miss") and f.get("needs_review")]
    fillers = [f for f in fillers if f not in unheard]
    settings, names = _settings(a)
    people = sorted({_who(f) for f in fillers + starts}, key=lambda w: W.ROLES.index(w) if w in W.ROLES else 9)
    pending = [f for f in fillers if f.get("needs_review") and not f.get("keep")]
    if not a.include_unreviewed:
        fillers = [f for f in fillers if f not in pending]
        if pending:
            print(f"skipping {len(pending)} unreviewed ambiguous word(s); "
                  "review them or pass --include-unreviewed", file=sys.stderr)
    try:
        X.check_spine(tree)
    except ValueError as e:
        _fail(e)
    fps = 1 / info["frame"]
    min_clear = max(settings(w)[0] for w in people or [None])
    audio = a.audio or D.load_media(a.fillers)
    have_audio = bool(audio) and Path(audio).exists()
    if not have_audio and (a.refine or min_clear > 0):
        sys.exit("Cutting needs the timeline audio, to check for clear breaks and "
                 "place edges in silence. Pass --audio Project.wav "
                 "(or --min-clear 0 --no-refine to cut blind).")

    marks, labels, to_cut = [], [], fillers
    if have_audio:
        samples, rate = R.read_pcm(audio)
        aud = C.Audio(samples, rate)
        shift = _shift(a.fillers, aud)
        words = _words(a.fillers)
        if words is None:
            print("note: words.json not found, so cuts aren't checked against real words",
                  file=sys.stderr)
        measured = [C.measure(f, aud, fps, shift, words) for f in fillers + unheard
                    if not f.get("keep")]
        to_cut, likely_cut, forced_idx = [], [], set()
        for who in people or [None]:
            mc, likely = settings(who)
            group = [m for m in measured if _who(m) == who]
            clear, tight = C.split(group, mc, fps, likely=likely and mc > 0)
            # rows Wayne switched off: never cut, left in with a marker
            skipped = [c for c in clear if c.get("force") is False]
            clear = [c for c in clear if c.get("force") is not False]
            for c in skipped:
                if c.get("possible_miss"):
                    continue  # gets its "Check" marker below
                t0 = c["sound"][0] if c.get("sound") else float(c["whisper_start"]) - shift
                marks.append((max(t0, 0.0), f"{who + ': ' if who else ''}Filler not cut: "
                              f"{c['text'].strip(',.?')} (you chose not to cut)"))
            lk_cut = [f for f in clear if f.get("likely_um")]
            likely_cut += lk_cut
            tag = f"{who}: " if who else ""
            if mc > 0:
                to_cut += clear
                forced = [m for m in group if m.get("force") is True and not m.get("keep")
                          and not any(c.get("index") == m.get("index") for c in clear)]
                for m in forced:
                    a_, b_ = C.forced_edges(m, samples, rate, fps, shift, audio=aud, words=words)
                    to_cut.append(dict(m, start=a_, end=b_, pre=0, post=0, forced=True,
                                        prev_end=None, next_start=None))
                    forced_idx.add(m.get("index"))
                tight = [m for m in tight if m.get("index") not in forced_idx]
                for m in tight:
                    t = (m["sound"][0] if m["sound"] else
                         float(m["start"]) - (0 if m.get("possible_miss") else shift))
                    if not m["sound"]:
                        why = "runs into speech"
                    elif C.too_hissy(m):
                        why = "sound has a hissy consonant: may be a word"
                    elif m.get("clash"):
                        why = f"sound overlaps '{m['clash']}'"
                    elif m["clear"] >= mc:
                        why = "pause too short to cut on a frame"
                    else:
                        why = f"{m['clear_before']:g}/{m['clear_after']:g} fr clear"
                    marks.append((max(t, 0.0),
                                  f"{tag}Filler not cut: {m['text'].strip(',.?')} ({why})"))
                label = names.get(who) or ""
                if who and label != who:
                    label = f"{who} = {label}"
                print(f"min clear {mc:g} frame(s){' (' + label + ')' if label else ''}: "
                      f"{len(clear) - len(lk_cut)} clear fillers cut, "
                      f"{len(forced)} cut by your choice, {len(skipped)} not cut by your choice, "
                      f"{len(lk_cut)} likely ums cut{'' if likely else ' (switch off)'}, "
                      f"{len(tight)} left in with a marker", file=sys.stderr)
            else:
                rest = R.refine_fillers(tight, samples, rate) if a.refine else tight
                to_cut += clear + rest
        for f in unheard:
            if (f.get("index") not in {l.get("index") for l in likely_cut}
                    and f.get("index") not in forced_idx):
                tag = f"{f['who']}: " if f.get("who") else ""
                marks.append((float(f["start"]), f"{tag}Check: sound, no word"))
        fs_cut = 0
        for f in starts:
            m = FS.measure(f, aud, fps, shift, words)
            chosen = f.get("approved") or f.get("force") is True
            if chosen:
                # Wayne chose to cut it: cleanly if possible, else the hand-cut way
                fc = m["cut"] or FS.forced_cut(f, aud, fps, shift)
                if fc:
                    to_cut = to_cut + [{"start": fc[0], "end": fc[1], "pre": 0, "post": 0}]
                    fs_cut += 1
                    if not m["cut"]:
                        print(f"note: #{f['index'] + 1} has no clean cut now; cut the hand-cut way "
                              f"(listen at it)", file=sys.stderr)
                    continue
            text = (FS.label(m) if not f.get("approved")
                    else f"{'Danish' if f.get('kind') == 'foreign' else 'False start'} (approved, not cut: {m['problem']}): "
                         f"{m['text'].strip(',.?')}")
            labels.append((*FS.span(m, shift), (f"{f['who']}: " if f.get("who") else "") + text))
        if starts:
            print(f"false starts: {fs_cut} cut, {len(starts) - fs_cut} labelled for review",
                  file=sys.stderr)
    elif starts:
        print("note: false starts need the timeline audio; none cut", file=sys.stderr)

    cuts = cut_ranges(to_cut, info["frame"], a.pre, a.post, a.merge_gap, info["duration"])
    n_pauses = 0
    if a.pauses:  # 1.2 (27 Dec): also trim the long pauses chosen on the Long pauses page
        from fillercut.pausecut import core as PZ
        try:
            doc = PZ.load_doc(a.pauses)
        except (PZ.PauseError, ValueError) as e:
            _fail(e)
        n_pauses = len(PZ.pause_ranges(doc, info["frame"], info["duration"]))
        cuts = PZ.add_pause_cuts(cuts, a.pauses, info["frame"], info["duration"], a.merge_gap)
    if labels and cuts:
        # a phrase that a bigger cut already removes (Danish inside a retake) needs no label
        def covered(lo, hi):
            span = max(hi - lo, 1e-6)
            inside = sum(max(0.0, min(hi, float(b)) - max(lo, float(c))) for c, b in cuts)
            return inside / span >= 0.8
        kept = [l for l in labels if not covered(l[0], l[1])]
        if len(kept) < len(labels):
            print(f"dropped {len(labels) - len(kept)} label(s) for phrases already inside a cut",
                  file=sys.stderr)
        labels = kept
    if marks:
        tree, placed = X.add_markers(tree, marks)
        print(f"added {placed} to-do marker(s)", file=sys.stderr)
    if labels:
        tree, placed = X.add_labels(tree, labels)
        print(f"added {placed} labelled false-start clip(s) with blue markers", file=sys.stderr)
    X.save(X.apply_cuts(tree, cuts, name=a.name), a.output)
    if a.validate:
        ok, msg = X.validate(a.output, tree.getroot().get("version"))
        print(msg, file=sys.stderr)
    saved = sum((b - c for c, b in cuts), Fraction(0))
    print(f"{len(cuts)} cuts, removed {float(saved):.2f}s "
          f"({int(saved / info['frame'])} frames), {len(marks)} markers, "
          f"{len(labels)} labelled false starts -> {a.output}")
    if a.pauses:
        print(f"{n_pauses} long pause{'' if n_pauses == 1 else 's'} trimmed")


def cmd_review(a):
    from . import review as V
    tc_start, df = 0, False
    if a.fcpxml:
        info = X.sequence_info(X.load(a.fcpxml))
        fps, tc_start, df = 1 / info["frame"], info["tc_start"], info["drop_frame"]
    elif a.fps:
        fps = Fraction(a.fps)
    else:
        sys.exit("review needs --fcpxml PROJECT or --fps N")
    settings, names = _settings(a)
    page, rows = V.build(a.fillers, a.output, fps, tc_start, df, audio=a.audio,
                         settings=settings, names=names, title=a.title)
    print(f"{len(rows)} fillers with clips -> {page}")


def _rewrite(path, data):
    """Save a report, keeping its earlier version beside it."""
    import json, shutil
    p = Path(path)
    backup = p.with_name(p.stem + " (before last change).json")
    shutil.copy2(p, backup)
    p.write_text(json.dumps(data, indent=1))


def cmd_false_starts(a):
    import json
    data = json.loads(Path(a.fillers).read_text())
    words = _words(a.fillers)
    if words is None:
        sys.exit("words.json not found next to the report")
    picks = json.loads(Path(a.picks).read_text())
    picks = picks["picks"] if isinstance(picks, dict) else picks
    try:
        new = FS.add_picks(data, words, picks)
    except ValueError as e:
        _fail(e)
    _rewrite(a.fillers, data)
    for f in new:
        print(f"#{f['index'] + 1}: [{f['text']}] -> {f['restart_text']}")
    print(f"{len(new)} false starts added to {a.fillers} (none approved yet)")


def cmd_foreign(a):
    """Flag Danish (not English) stretches; they start approved (Cut on)."""
    import json
    from . import foreign as Fo
    data = json.loads(Path(a.fillers).read_text())
    words = _words(a.fillers)
    if words is None:
        sys.exit("words.json not found next to the report")
    spans = None
    if a.spans:
        sp = json.loads(Path(a.spans).read_text())
        spans = [(int(x["from"]), int(x["to"])) for x in (sp["spans"] if isinstance(sp, dict) else sp)]
    audio = None
    media = data.get("media")
    if media and Path(media).exists():
        samples, rate = R.read_pcm(media)
        audio = C.Audio(samples, rate)
    else:
        print("note: no timeline audio, so untranscribed talking isn't checked", file=sys.stderr)
    new = Fo.add(data, words, spans, audio=audio)
    _rewrite(a.fillers, data)
    for f in new:
        print(f"#{f['index'] + 1}: {'possible ' if f.get('gap') else ''}Danish [{f['text']}] -> {f['restart_text']}"
              f"{'' if f['approved'] else ' (kept by Wayne)'}")
    print(f"{len(new)} Danish stretch(es) flagged in {a.fillers}, cut on by default")


def cmd_approve(a):
    import json
    data = json.loads(Path(a.fillers).read_text())
    fs = {f["index"] + 1: f for f in data["fillers"] if f.get("type") == "false_start"}
    wanted = set(a.numbers)
    bad = wanted - set(fs)
    if bad:
        sys.exit(f"not false-start rows: {sorted(bad)} (false starts are {sorted(fs)})")
    for n, f in fs.items():
        if a.only:
            f["approved"] = n in wanted
        elif n in wanted:
            f["approved"] = not a.undo
    _rewrite(a.fillers, data)
    on = sorted(n for n, f in fs.items() if f["approved"])
    print(f"approved false starts: {on or 'none'}")


def cmd_speaker(a):
    if a.frames is None:
        for k, v in sorted(S.load().items()):
            print(f"{k}: {v['min_clear']:g} frames" + (f"  ({v['note']})" if v.get("note") else ""))
        if a.name:
            print(f"{a.name}: {S.min_clear(a.name):g} frames")
        return
    v = S.save(a.name, a.frames, a.note or "", likely_ums=a.likely_ums)
    lk = v.get("likely_ums", S.DEFAULT_LIKELY_UMS)
    print(f"saved {a.name}: {v['min_clear']:g} frames, likely ums {'on' if lk else 'off'}")


def main(argv=None):
    p = argparse.ArgumentParser(prog="fillercut", description=__doc__)
    sub = p.add_subparsers(dest="cmd", required=True)

    t = sub.add_parser("transcribe", help="word-level transcript of timeline audio")
    t.add_argument("media")
    t.add_argument("-o", "--output", default="words.json")
    t.add_argument("--model", default="large-v3")
    t.add_argument("--language", default=None, help="e.g. en (default: auto)")
    t.add_argument("--threads", type=int, default=None,
                   help="CPU threads (default: number of performance cores)")
    t.add_argument("--fill", action=argparse.BooleanOptionalAction, default=True,
                   help="transcribe stretches Whisper skipped again (default on)")
    t.set_defaults(func=cmd_transcribe)

    fi = sub.add_parser("fill", help="transcribe stretches Whisper skipped again (before align)")
    fi.add_argument("words")
    fi.add_argument("--audio", help="timeline WAV (default: the file transcribed)")
    fi.add_argument("--model", default="large-v3")
    fi.add_argument("--language", default=None)
    fi.add_argument("--threads", type=int, default=None)
    fi.set_defaults(func=cmd_fill)

    al = sub.add_parser("align", help="line words up with the audio (forced alignment, wav2vec2)")
    al.add_argument("words")
    al.add_argument("--audio", help="timeline WAV (default: the file transcribed)")
    al.add_argument("--again", action="store_true", help="redo from Whisper's original times")
    al.set_defaults(func=cmd_align)

    he = sub.add_parser("held", help='add words held as an "er" (a long "a") as fillers')
    he.add_argument("fillers")
    he.set_defaults(func=cmd_held)

    rt = sub.add_parser("retime", help="move a report onto aligned word times, keeping all decisions")
    rt.add_argument("fillers")
    rt.set_defaults(func=cmd_retime)

    d = sub.add_parser("detect", help="find fillers, write CSV + JSON report")
    d.add_argument("words")
    d.add_argument("--fcpxml", help="project XML (for frame rate)")
    d.add_argument("--fps", help="frame rate if no --fcpxml, e.g. 25 or 30000/1001")
    d.add_argument("-o", "--output", default="fillers.json")
    d.add_argument("--csv", default="fillers.csv")
    d.add_argument("--words", dest="words_list", default=",".join(D.DEFAULT_FILLERS),
                   help="comma-separated fillers to cut")
    d.add_argument("--ambiguous", default=",".join(D.DEFAULT_AMBIGUOUS),
                   help="comma-separated words flagged for context review")
    d.add_argument("--audio", help="timeline WAV for the missed-filler check "
                   "(default: the file transcribed)")
    d.add_argument("--gaps", action=argparse.BooleanOptionalAction, default=True,
                   help="add rows for sound between words with no word (default on)")
    d.set_defaults(func=cmd_detect)

    c = sub.add_parser("cut", help="write a new FCPXML with fillers removed")
    c.add_argument("project")
    c.add_argument("fillers")
    c.add_argument("-o", "--output", required=True)
    c.add_argument("--pre", type=int, default=1, help="frames of filler kept at its start")
    c.add_argument("--post", type=int, default=1, help="frames of filler kept at its end")
    c.add_argument("--merge-gap", type=int, default=2, help="merge cuts closer than N frames")
    c.add_argument("--include-unreviewed", action="store_true")
    c.add_argument("--audio", help="timeline WAV for edge refinement "
                   "(default: the file transcribed)")
    c.add_argument("--refine", action=argparse.BooleanOptionalAction, default=True,
                   help="move cut edges to the quietest point within 80 ms (default on)")
    c.add_argument("--min-clear", type=float, default=None,
                   help="frames of quiet needed before AND after a filler to cut it "
                   f"(default: the speaker's setting, else {S.DEFAULT_MIN_CLEAR}); "
                   "fillers without that are left in with a to-do marker. 0 cuts all")
    c.add_argument("--speaker", help="use this speaker's saved --min-clear and likely-um switch")
    c.add_argument("--host-as", help="use this saved speaker's settings for the Host")
    c.add_argument("--guest-as", help="use this saved speaker's settings for the Guest")
    c.add_argument("--name", help='project name in Final Cut Pro (default: "<name> (fillers cut)")')
    c.add_argument("--likely-ums", action=argparse.BooleanOptionalAction, default=None,
                   help="also cut short isolated sounds with no word (likely ums Whisper "
                   "missed), when they have the clear breaks too (default: speaker's "
                   "setting, else on)")
    c.add_argument("--pauses", help="report/pauses.json: also trim the long pauses chosen in it (1.2)")
    c.add_argument("--validate", action=argparse.BooleanOptionalAction, default=True,
                   help="check the output against Final Cut Pro's FCPXML DTD")
    c.set_defaults(func=cmd_cut)

    v = sub.add_parser("review", help="slider page with sound clips, to choose --min-clear")
    v.add_argument("fillers")
    v.add_argument("-o", "--output", required=True, help="folder for the page and its clips")
    v.add_argument("--fcpxml")
    v.add_argument("--fps")
    v.add_argument("--audio")
    v.add_argument("--speaker")
    v.add_argument("--host-as")
    v.add_argument("--guest-as")
    v.add_argument("--min-clear", type=float, default=None)
    v.add_argument("--title")
    v.add_argument("--likely-ums", action=argparse.BooleanOptionalAction, default=None)
    v.set_defaults(func=cmd_review)

    fs = sub.add_parser("false-starts", help="add Claude's false-start picks to a report")
    fs.add_argument("fillers")
    fs.add_argument("picks", help='JSON: {"picks": [{"from": i, "to": j, "restart": k, "why": ""}]}')
    fs.set_defaults(func=cmd_false_starts)

    fo2 = sub.add_parser("foreign", help="flag Danish (not English) stretches, cut on by default")
    fo2.add_argument("fillers")
    fo2.add_argument("--spans", help='JSON {"spans": [{"from": i, "to": j}]} to use instead of the automatic finder')
    fo2.set_defaults(func=cmd_foreign)

    ap = sub.add_parser("approve", help="approve false starts for cutting, by row number")
    ap.add_argument("fillers")
    ap.add_argument("numbers", nargs="*", type=int)
    ap.add_argument("--only", action="store_true", help="approve exactly these, un-approve the rest")
    ap.add_argument("--undo", action="store_true", help="un-approve these")
    ap.set_defaults(func=cmd_approve)

    ro = sub.add_parser("roles", help="label who speaks each word: Host or Guest")
    ro.add_argument("words")
    ro.add_argument("--turns", help='mixed mic: JSON {"turns": [{"from": word, "who": "Host"}]}')
    ro.add_argument("--host", help="separate mics: the Host's WAV")
    ro.add_argument("--guest", help="separate mics: the Guest's WAV")
    ro.set_defaults(func=cmd_roles)

    mx = sub.add_parser("mix", help="separate mics: one timeline WAV from the Host and Guest WAVs")
    mx.add_argument("host")
    mx.add_argument("guest")
    mx.add_argument("-o", "--output", required=True)
    mx.set_defaults(func=cmd_mix)

    wh = sub.add_parser("who", help="fix who said a row, e.g. 12=Guest 40=Host")
    wh.add_argument("fillers")
    wh.add_argument("changes", nargs="+")
    wh.set_defaults(func=cmd_who)

    fo = sub.add_parser("force", help="Wayne's Cut buttons: cut these rows, or --skip rows")
    fo.add_argument("fillers")
    fo.add_argument("numbers", nargs="*", type=int, help="rows to cut")
    fo.add_argument("--skip", nargs="*", type=int, default=[], help="rows never to cut")
    fo.add_argument("--only", action="store_true", help="these choices replace all earlier ones")
    fo.add_argument("--undo", action="store_true", help="put these rows back to automatic")
    fo.set_defaults(func=cmd_force)

    sp = sub.add_parser("speaker", help="save or show a speaker's clear-break setting")
    sp.add_argument("name", nargs="?")
    sp.add_argument("frames", nargs="?", type=float)
    sp.add_argument("--note")
    sp.add_argument("--likely-ums", action=argparse.BooleanOptionalAction, default=None)
    sp.set_defaults(func=cmd_speaker)

    a = p.parse_args(argv)
    a.func(a)


if __name__ == "__main__":
    main()

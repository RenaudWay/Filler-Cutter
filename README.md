# Filler Cutter

Cuts the "um"s and "er"s out of interviews edited in **Final Cut Pro**. You export your timeline as XML, Filler Cutter finds every filler word, false start and stray chat, you listen and choose what goes, and it gives you back a new timeline to import into Final Cut, with the cuts made.

![The Interviews page](guide/screen-interviews.png)

**For Apple Mac:** Apple Silicon (M1 or later), macOS 14 Sonoma or later, Final Cut Pro.

## Download

Get **Filler Cutter.zip** (version 1.1, 1.7 GB) and **Filler Cutter guide.pdf** from the [Releases](../../releases) page.

1. Double-click **Filler Cutter.zip** to unzip it.
2. Drag **Filler Cutter** into your **Applications** folder.
3. Open it. The first time, macOS shows **"Filler Cutter" Not Opened**, because the app isn't from the App Store. Press **Done** (never Move to Bin), then go to **System Settings → Privacy & Security**, press **Open Anyway** and confirm. After that it opens normally.

Everything it needs is inside the app (its own Python, the speech models and ffmpeg), so there's nothing else to install. The PDF guide explains each step.

## What's new in 1.1 (17 December 2026)

- **The Review page opens before any interview has been run.** It shows example rows (Host and Guest, 00:00:00:00, "(text appears here)") laid out exactly like a real review, with every key and setting in place, a short note on what each one does, and three steps to get started. The real ums replace the example rows once an interview has been run.
- **The Review key on the Interviews page is always there**, instead of being dimmed until an interview is ready.
- **Orange keys never look greyed out** (Start, Save choices, Use in export, Leave out of export), even while they can't be pressed yet.

## How it works

1. In Final Cut Pro, export the timeline: **File → Export XML…**
2. In **Movies → Filler Cutter Files**, make a folder for the interview and put the XML in it, with the sound (one mixed WAV, or one WAV per mic with **Host** and **Guest** in the names).
3. In Filler Cutter, choose the folder, pick **Mixed mic** or **Two mics**, and press **Start**. It writes down every word and its exact timing.
4. **Review:** every filler is a row. Press **If Cut** to hear how it will sound, and switch **Cut** on for what goes.
5. **Export:** Filler Cutter makes a new XML next to the old one and shows it in Finder. In Final Cut: **File → Import → XML…**

![The Review page](guide/screen-review.png)

## What it does

- Finds "um", "er", "ah" and the like, with the exact frames to cut, so the words around them stay whole
- Marks false starts ("for, since I was…") and stretches that aren't in English
- An **If Cut** button on every row to hear each cut before it's made, with a volume boost for quiet speakers
- Silent frames and "cut likely ums" set per speaker, and remembered for next time
- Angle switching for multicam: cuts to whoever is talking, with close-ups, two-shots and cutaways
- Keeps up to four interviews at a time, in its own window, with light and dark looks

![Angle switching](guide/screen-angles.png)

## Privacy

Filler Cutter runs on your Mac. Your interviews never leave it. The only part that uses the internet is the optional **Claude toggle**, which asks Claude (through Claude Code, if you have it installed and signed in) for a second opinion on false starts and doubtful words. With it off, nothing is sent anywhere.

## Credits

Filler Cutter is made by **RenaudWay Corp**. It is built on the work of others; see [CREDITS.md](CREDITS.md) for each part and its licence, including:

- **Whisper large-v3** by OpenAI, run with **faster-whisper** and **CTranslate2**, for the words
- **wav2vec2-base-960h** by Meta AI, for the exact word timing
- **FFmpeg**, for reading the sound
- **Python**, **NumPy** and **PyAV**

## Licence

Filler Cutter is free software: you can use, share and change it under the terms of the **GNU General Public License v3 or later**. See [LICENSE](LICENSE). If you share a changed version, you share its source code too.

It comes with **no warranty**, as the licence explains.

## Building it yourself

See [BUILDING.md](BUILDING.md).

## More from RenaudWay

- [Voice Maker](https://github.com/RenaudWay/Voice-Maker): type a line, hear it, save it as a WAV or AIFF
- [Krugerrand Tracker](https://github.com/RenaudWay/Krugerrand-Tracker): the live value of a 1 oz gold Krugerrand, with charts
- [Drive Downloader](https://github.com/RenaudWay/Drive-Downloader): downloads every file in a Google Drive folder at once

All of them are free software under the GNU General Public License v3 or later.

You are helping cut filler words out of an interview. Some words are fillers only sometimes ("so", "like", "you know", "I mean", "right", "actually", "basically", "literally").

Read `$rows` in this folder. Each line is a row number, the word, who said it, and the words around it, with the word itself in [ ]. If you need more context, `$transcript` has the whole transcript with numbered words.

For every row, decide from the context:
- **cut:** it is a filler, and the sentence reads the same without it. For example "it was, [like,] huge", "[so,] um, yeah", "[you know,] I went there".
- **keep:** it carries meaning. For example "I [like] that", "[so] that we can", "[you know] the answer", "[right] now", a "Right." that answers the other person, a "so" that joins two ideas.

When unsure, keep it. Every row goes in exactly one list.

Write exactly one file, `$out`, in this folder, and nothing else. It must be JSON in this shape, using the row numbers from `$rows`:

{"cut": [3, 17], "keep": [5, 9, 12]}

Don't change any other file. When `$out` is written, reply with one short line saying how many you cut and kept.

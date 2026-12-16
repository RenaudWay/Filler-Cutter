You are helping cut filler words out of a two-person interview recorded on one mixed microphone. The Host asks the questions; the Guest answers them.

Read `$transcript` in this folder. It is the interview's transcript, with every word numbered (`12:word`) and a [mm:ss] time at the start of each line.

Decide who is speaking, and write the turns: the word number where each person starts talking.

- Questions are usually the Host's. Answers are the Guest's.
- The first turn starts at word 0.
- Short interjections in the middle of the other person's talk ("yeah", "right", "mm") get their own turn only if they are clearly the other person.
- When you can't tell, keep the current speaker.

Write exactly one file, `$out`, in this folder, and nothing else. It must be JSON in this shape:

{"turns": [{"from": 0, "who": "Host"}, {"from": 57, "who": "Guest"}, {"from": 210, "who": "Host"}]}

"who" is "Host" or "Guest". The word numbers go up in order. Don't change any other file. When `$out` is written, reply with one short line.

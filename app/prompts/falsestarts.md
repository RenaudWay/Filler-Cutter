You are helping cut false starts out of an interview. A false start is a phrase the speaker abandons and then restarts, for example "you know, what is, um, | what do you think…": the abandoned part is "you know, what is, um," and the restart is "what".

Read `$transcript` in this folder. It is the interview's transcript, with every word numbered (`12:word`), a [mm:ss] time at the start of each line and, where known, who is speaking.

Pick only the clear false starts:
- The speaker stops a phrase and starts it again, or starts a different sentence.
- Removing the abandoned words leaves a sentence that reads naturally and means the same.
- Skip stutters of one word ("to, to, to") and anything whose removal changes the meaning.
- When unsure, leave it out. The editor approves every pick by hand afterwards.

For each pick give: "from" (the first abandoned word), "to" (the last abandoned word), "restart" (the first word of the restart, which is kept) and "why" (a few words). from <= to < restart.

Write exactly one file, `$out`, in this folder, and nothing else. It must be JSON in this shape:

{"picks": [{"from": 469, "to": 472, "restart": 473, "why": "\"they, I also mean,\" abandoned; restarts \"they can train\""}]}

If there are none, write {"picks": []}. Don't change any other file. When `$out` is written, reply with one short line saying how many you picked.

# Credits and licences

Filler Cutter's own code is © RenaudWay Corp, under the GNU General Public License v3 or later (see LICENSE).
The released app also contains the following, each under its own licence:

| Part | What it does | Licence |
|---|---|---|
| [Python 3.14](https://www.python.org) | runs the app | Python Software Foundation License |
| [Whisper large-v3](https://github.com/openai/whisper) by OpenAI | writes down the words | MIT |
| [faster-whisper](https://github.com/SYSTRAN/faster-whisper) and [CTranslate2](https://github.com/OpenNMT/CTranslate2) | run Whisper | MIT |
| [wav2vec2-base-960h](https://huggingface.co/facebook/wav2vec2-base-960h) by Meta AI | exact word timing | Apache 2.0 |
| [FFmpeg 9.1](https://ffmpeg.org), Apple Silicon builds from [ffmpeg.martin-riedl.de](https://ffmpeg.martin-riedl.de) | reads the sound | GNU GPL v3 (this build) |
| [NumPy](https://numpy.org) | maths | BSD-3-Clause |
| [PyAV](https://github.com/PyAV-Org/PyAV) | reads audio | BSD-3-Clause |
| tokenizers, huggingface_hub, hf_xet | used by faster-whisper | Apache 2.0 |
| PyYAML, tqdm, pydantic, anyio, h11, typer, filelock and the other small Python packages inside the app | helpers | MIT, BSD, ISC, MPL-2.0 or Apache 2.0, as listed in each package's folder inside the app |

**FFmpeg source:** FFmpeg's source code is at https://ffmpeg.org/download.html (release 9.1), and the scripts used to make the builds in the app are published at https://ffmpeg.martin-riedl.de. A copy of the FFmpeg 9.1 source (`ffmpeg-9.1-source.tar.xz`, from https://ffmpeg.org/releases/ffmpeg-9.1.tar.xz, SHA-256 `1a4d394ae63d190a526cd052eb4415c156b5c5e2df37efab41a7de0b8fde2433`) is also attached to each release, next to the app.

The optional Claude toggle uses **Claude Code** by Anthropic, if it is installed on the Mac. It is not part of Filler Cutter.

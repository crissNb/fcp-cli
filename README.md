# fcp-cli

Lets AI agents, and people, edit **Final Cut Pro** projects from the command line: from one cut to a complete YouTube video or TikTok edit.

![fcp-cli — Final Cut Pro from the command line](assets/hero.png)

You bring the footage and a recorded voice or a song. The agent writes a storyboard, `fcp-cli` builds the timeline, and you finish it in Final Cut Pro.

## Demo

![fcp-cli workflow demo](assets/demo.gif)

[Watch demo with audio (MP4)](assets/demo.mp4)

<details>
<summary>Real timeline contact sheet from <code>fcp-cli project preview</code></summary>

![fcp-cli timeline contact sheet](assets/preview.png)

</details>

## Install

Needs macOS, Python 3.10 or later, and Final Cut Pro (tested with 13.0.1).

```bash
brew install ffmpeg whisper-cpp
uv tool install -e .
```

Transcribing speech also needs one of the `whisper-cpp` models.

To teach your coding agent how to use it:

**Claude Code** (marketplace plugin — run `/plugin install fcp-cli --marketplace crissNb/fcp-cli` inside Claude Code, or from a terminal):

```bash
claude plugin marketplace add crissNb/fcp-cli
claude plugin install fcp-cli@fcp-cli
```

Pass `--scope project` inside a specific footage folder to limit the plugin to that folder.

**Codex & OpenCode** (open Agent Skills standard):

```bash
npx skills add crissNb/fcp-cli
```

**Antigravity** (from a clone of this repo):

```bash
agy plugin install .
```

## Use it with an agent

Open your agent in the folder with your footage and ask:

> Make a chaotic devlog from voiceover.wav. The gameplay is in broll/.

> Make a 20-second TikTok edit from the clips in clips/ to song.mp3.

## Profiles

A profile is an editing style: pacing, text, sounds, and rules for the agent.

| Profile | For |
|---|---|
| `chaotic-devlog` | Fast, overedited comedy devlogs with punchy gags and deadpan pauses |
| `short-form` | Vertical talking videos with word-by-word captions |
| `montage-edit` | Edits led by a song, cut on the beat |

**Make your own:** tell your agent "Read how-to-add-new-profile.md and make a profile for my videos." It is all in [how-to-add-new-profile.md](how-to-add-new-profile.md).

## Use it by hand

```bash
fcp-cli media transcribe voiceover.wav
fcp-cli project create video.fcpxml --profile chaotic-devlog
fcp-cli story build video.fcpxml storyboard.json
fcp-cli project check video.fcpxml
fcp-cli project levels video.fcpxml
fcp-cli project preview video.fcpxml
fcp-cli fcp import video.fcpxml
```

A storyboard lists what is said and what is seen meanwhile:

```json
{
  "voice": "voiceover.wav",
  "words": "voiceover.words.json",
  "beats": [
    {"say": "Making games is hard.", "show": "gameplay.mov",
     "text": {"text": "(it is)", "style": "aside", "on": "hard"}},
    {"say": "So I made a monster.", "show": "monster.png",
     "do": [{"op": "motion.zoom_punch", "on": "monster"}]}
  ]
}
```

| To see | Run |
|---|---|
| All 86 operations, or one of them | `fcp-cli schema`, `fcp-cli schema gag.freeze` |
| Every storyboard key | `fcp-cli story schema` |
| See what changed after editing in Final Cut Pro | `fcp-cli project diff video.fcpxml exported.fcpxmld` |
| Undo the last change | `fcp-cli project undo video.fcpxml` |

## Limits

- Previews leave out transitions and most effects.
- Magnetic Mask, tracking, and color wheels have to be done in Final Cut Pro.

## Development

```bash
PYTHONPATH=src python3 -m unittest discover -s tests
```

The tests also run every command and example in this file, the profile guide, and the [skills](skills/).

MIT License

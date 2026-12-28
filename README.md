# fcp-cli

Lets coding agents, and people, edit **Final Cut Pro** projects from the command line: from a single cut to a full YouTube video or TikTok edit.

![fcp-cli — Final Cut Pro from the command line](assets/hero.png)

Teach it your editing style from an existing Final Cut Pro event once, then bring your next voiceover or song and footage. The agent builds the timeline, `fcp-cli` checks pacing and audio levels, and you finish it in Final Cut Pro.

## Demo

![fcp-cli workflow demo](assets/demo.gif)

[Watch demo with audio (MP4)](assets/demo.mp4)

<details>
<summary>Real timeline contact sheet from <code>fcp-cli project preview</code></summary>

![fcp-cli timeline contact sheet](assets/preview.png)

</details>

## Get started

Requires macOS, Python 3.10+, [uv](https://docs.astral.sh/uv/), and Final Cut Pro (tested with 13.0.1).

### 1. Install and set up

```bash
uv tool install git+https://github.com/crissNb/fcp-cli
fcp-cli setup
```

`fcp-cli setup` walks through checking `ffmpeg`, `whisper-cpp`, and a local speech model, then installs the bundled skills into whichever agents you use (Claude Code, Codex, OpenCode, Antigravity, or Cursor).

Update both the CLI and installed skills anytime:

```bash
fcp-cli update
```

<details>
<summary>Alternative: install agent plugins via marketplace or from a local clone</summary>

**Claude Code:**

```bash
claude plugin marketplace add crissNb/fcp-cli
claude plugin install fcp-cli@fcp-cli
```

**Codex & OpenCode** (Agent Skills standard):

```bash
npx skills add crissNb/fcp-cli
```

**Antigravity** (from a clone):

```bash
agy plugin install .
```

**CLI from a local clone:**

```bash
brew install ffmpeg whisper-cpp
uv tool install -e .
```

</details>

### 2. Create your profile

A profile is one JSON file holding your pacing, fonts, sound levels, asset folders, and editing rules.

Export an existing Final Cut Pro event or finished project (**File > Export XML**), open your agent, and ask:

> Create a profile from MyEvent.fcpxmld.

The `creating-editing-profiles` skill runs `fcp-cli profile analyze`, previews frames, asks only what the XML cannot show (like what you never do), and saves your profile as the default.

Or start with one of the built-in profiles:

| Profile | For |
|---|---|
| `chaotic-devlog` | Fast, overedited comedy devlogs with punchy gags and deadpan pauses |
| `short-form` | Vertical talking videos with word-by-word captions |
| `montage-edit` | Edits led by a song, cut on the beat |

Full schema and manual reference: [how-to-add-new-profile.md](how-to-add-new-profile.md).

### 3. Edit your next video

Open your agent in the folder with your footage and ask:

> Edit this folder with voiceover.wav in my style.

> Make a chaotic devlog from voiceover.wav. The gameplay is in broll/.

> Make a 20-second TikTok edit from clips/ to song.mp3.

After tweaking the result in Final Cut Pro, export XML again and ask your agent to update your profile. It compares the two versions with `fcp-cli project diff` and saves your repeated habits for next time.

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

| Task | Command |
|---|---|
| Check setup or re-sync skills | `fcp-cli setup --check`, `fcp-cli setup --skills-only` |
| Update CLI and installed skills | `fcp-cli update` |
| Analyze an exported FCP event | `fcp-cli profile analyze MyEvent.fcpxmld` |
| List all 86 operations, or one | `fcp-cli schema`, `fcp-cli schema gag.freeze` |
| Every storyboard key | `fcp-cli story schema` |
| See what changed in Final Cut Pro | `fcp-cli project diff video.fcpxml exported.fcpxmld` |
| Undo the last change | `fcp-cli project undo video.fcpxml` |

## Limits

- Previews leave out transitions and most effects.
- Magnetic Mask, tracking, and color wheels stay in Final Cut Pro.

## Development

```bash
PYTHONPATH=src python3 -m unittest discover -s tests
```

The tests run every command and example in this file, the profile guide, and the [skills](skills/).

MIT License

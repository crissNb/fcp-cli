# fcp-cli

Edit **Final Cut Pro** projects from the command line, by hand or with a coding agent.

![fcp-cli demo](assets/demo.gif)

[Watch with audio (MP4)](assets/demo.mp4) · [Website](https://crissnb.github.io/fcp-cli/)

## Install

Requires macOS, Python 3.10+, [uv](https://docs.astral.sh/uv/), and Final Cut Pro.

```bash
uv tool install git+https://github.com/crissNb/fcp-cli
fcp-cli setup
```

`fcp-cli setup` installs missing tools (`ffmpeg`, `whisper-cpp`, speech model) and adds the skills to Claude Code, Codex, OpenCode, Antigravity, or Cursor. Run `fcp-cli update` to pull the latest version and refresh skills.

<details>
<summary>Marketplace plugins or local clone</summary>

```bash
# Claude Code
claude plugin marketplace add crissNb/fcp-cli
claude plugin install fcp-cli@fcp-cli

# Codex & OpenCode
npx skills add crissNb/fcp-cli

# Antigravity (from a local clone)
agy plugin install .
```

</details>

## Quick start

**1. Teach it your style** (optional — or use `chaotic-devlog`, `short-form`, `montage-edit`):
In Final Cut Pro, select an existing event or project and choose **File > Export XML**, then tell your agent:

> Create a profile from MyEvent.fcpxmld.

It reads your pacing, fonts, sound levels, and asset folders, asks only what is missing, and saves your default profile ([profile guide](how-to-add-new-profile.md)).

**2. Cut your next video:**
Open your agent in your footage folder and ask:

> Edit clips/ with voiceover.wav in my style.

After tweaking the edit in Final Cut Pro, export XML again and tell your agent to update your profile (`fcp-cli project diff`).

## CLI basics

```bash
fcp-cli profile analyze MyEvent.fcpxmld
fcp-cli media transcribe voiceover.wav
fcp-cli project create video.fcpxml --profile short-form
fcp-cli story build video.fcpxml storyboard.json
fcp-cli project preview video.fcpxml
fcp-cli fcp import video.fcpxml
```

Run `fcp-cli schema` for all 86 operations, `fcp-cli story schema` for storyboard keys, and `fcp-cli project undo video.fcpxml` to revert an edit. Magnetic Mask, tracking, and color wheels stay in Final Cut Pro.

## Tests

```bash
PYTHONPATH=src python3 -m unittest discover -s tests
```

MIT License

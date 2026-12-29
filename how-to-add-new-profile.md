# How to add a new profile

A profile is one JSON file that teaches `fcp-cli` a creator's style. With it, an agent edits like that creator without being told every time.

**Fastest way:** once you have run `fcp-cli setup`, export an existing Final Cut Pro event or project (File > Export XML), open your agent, and run the `/create-profile` skill:

> /create-profile MyEvent.fcpxmld

The bundled `create-profile` skill handles the rest automatically. The guide below is the full reference if you want to inspect the schema or build a profile by hand.

```
- [ ] 1. Ask about the style
- [ ] 2. Analyze finished projects or an exported event
- [ ] 3. Write the profile
- [ ] 4. Check it; fix and repeat until it loads
- [ ] 5. Try it on a short edit and show the user
- [ ] 6. Adjust until the user agrees
```

## 1. Ask about the style

Ask only what the files cannot tell you:

- What should the profile be called? Use lowercase letters, digits, and hyphens.
- What kind of videos is it for, and what leads the edit: a voice, a talking head, or a song?
- Which finished projects show the style best? Get the exported `.fcpxml` or `.fcpxmld` files.
- What do they always do, and what do they never do?
- Where are their own sound effects, songs, images, and memes?

## 2. Analyze finished projects or an exported event

Numbers from real projects beat descriptions. Pass an exported Event (`.fcpxmld`), one or more project XMLs, or a folder of exports to `profile analyze`:

```bash
fcp-cli profile analyze MyEvent.fcpxmld --json
fcp-cli profile analyze finished-1.fcpxmld finished-2.fcpxmld --json
```

This lists every timeline in the event, skips empty or sub-5-second scratch timelines, and extracts pacing targets, music and voice volumes, real speech-vs-music margins via `fcp-cli project levels`, clustered fonts and text positions, recurring sound effects and effects, and candidate `sfx_dirs` and `media_dirs`. To inspect only specific timelines inside a multi-project event, pass `--project`:

```bash
fcp-cli profile analyze MyEvent.fcpxmld --project "Episode 4" --json
```

Then look at the edit, because numbers do not show taste. Preview a busy part and a calm part, and open the pictures:

```bash
fcp-cli project preview MyEvent.fcpxmld --project "Episode 4" --from 0 --to 30 --count 24 -o opening.jpg --json
```

No finished projects? Use the user's answers, start from the closest included profile, and tell the user that the numbers are guesses.

## 3. Write the profile

Save it as `NAME.json` in one of these folders:

| Folder | Works |
|---|---|
| `~/.config/fcp-cli/profiles/` | everywhere for this user; the usual choice |
| `.fcp-cli/profiles/` | in this folder only |

A project remembers the name of its profile, not its contents. On another computer, copy the file too, or add `--profile none` to commands.

Both folders stay out of this repository. A profile can hold private file paths and somebody's personal style, so do not commit or publish it unless the user asks.

Write only what differs from the profile it builds on. This is a complete example:

```json
{
  "name": "cozy-cooking",
  "description": "Calm cooking videos: long close-ups, soft music, and small handwritten notes.",
  "when_to_use": "The user wants a cooking or recipe video, or asks for their cozy style.",
  "project": {"format": "4k", "fps": "25"},
  "story": {"pad": 0.15, "max_pause": 0.6},
  "brief": [
    "The voice leads, but let the food breathe: hold a close-up for a full second after a sentence ends.",
    "Change the picture 8 to 12 times a minute, on the word that names the ingredient or the step.",
    "Write amounts on screen once, in style note, when the ingredient lands in the bowl.",
    "Push in slowly with `motion.zoom_in` on anything that sizzles or melts. Never shake the camera.",
    "Show the finished dish as a framed photo with `clip.card`. Its small pop is the only sound effect."
  ],
  "targets": {"visual_changes_per_min": [8, 12], "sfx_per_min": [0, 3], "music_db": [-26, -20]},
  "defaults": {
    "audio.music_add": {"volume_db": -23, "fade_in": "2s", "fade_out": "3s"},
    "title.add": {"style": "note"},
    "clip.card": {"scale": 0.85, "sfx": "pop"}
  },
  "text_styles": {
    "note": {"about": "handwritten amount beside the food", "font": "Bradley Hand", "font_face": "Bold", "font_size": 64, "position": [420, -300], "animation": "fade"}
  },
  "sfx": {
    "pop": {"files": ["Soft Pop"], "search": "pop", "volume_db": -16}
  },
  "assets": {"sfx_dirs": ["~/Movies/Sounds"], "media_dirs": ["~/Movies/Images", "~/Music/Cooking"]}
}
```

### Sections

Only `name`, `description`, `when_to_use`, and `brief` are needed for a useful profile.

| Section | Holds |
|---|---|
| `name` | same as the file name |
| `description` | what the style looks like, in one sentence |
| `when_to_use` | the requests that should lead an agent to it |
| `extends` | a profile to build on; without it, the neutral `base` |
| `brief` | the style guide: 5 to 12 rules an agent follows while editing |
| `targets` | `[lowest, highest]` for what `project check` measures |
| `defaults` | settings for operations, used when a command leaves them out |
| `story` | `pad` and `max_pause` in seconds, for cutting the voice, and `captions`, a caption style |
| `project` | `format`, `fps`, `audio_rate`, `audio_layout` |
| `text_styles` | named looks for text, with `position` in pixels from the center |
| `caption_styles` | the same for word-by-word captions |
| `looks` | named groups of effects |
| `sfx` | sound names: exact `files` first, then a `search` if none is found |
| `templates` | short names for the user's own titles and transitions, ending in one that comes with Final Cut Pro |
| `assets` | `sfx_dirs`, folders with sounds, and `media_dirs`, folders with the user's own images, memes, and songs; a file in them can be used by its name alone, and `fcp-cli media find` lists them |

To see how a section is written, print one that works: `fcp-cli profile show chaotic-devlog --section looks`.
For the settings of an operation: `fcp-cli schema title.add`.

### Targets

`visual_changes_per_min`, `opening_visual_changes_per_min` (first 30 seconds), `voice_cuts_per_min`, `titles_per_min`, `sfx_per_min`, `music_db`, `music_under_speech_db` (how far music stays under the voice, measured by `fcp-cli project levels`), `effects_under_speech_db` (the same for sounds and clip audio that run on under speech), and `max_still_seconds`, which is one number.

Use the lowest and highest value over all finished projects. With only one project, allow about a third more and less. Leave out what does not matter for the style.

### The brief

It shapes the edit more than everything else. Write it like instructions to a stand-in editor:

- Say when and how often. "A dry aside about once a minute" is useful, "funny text" is not.
- Name the operation in backticks and the style by its name.
- Include what the creator never does.
- Describe what the finished projects show. Ask the user when they disagree with the answers from step 1.

## 4. Check it

```bash
fcp-cli profile show cozy-cooking --json
```

This reads the file and refuses unknown sections, operations, and settings, with a hint. Fix it and run it again. The profile is then in `fcp-cli profile list`, where agents look for it.

## 5. Try it

Build 20 to 30 seconds from the user's own footage. The steps are in [the video skill](skills/editing-viral-youtube/SKILL.md). Then:

```bash
fcp-cli project check try.fcpxml --json
fcp-cli project preview try.fcpxml --count 24 --json
```

Put the preview next to the one from step 2. Do the text, framing, and rhythm look like the same person made them?

## 6. Adjust

Show the user the preview and ask what is wrong. Put every answer into the file: a number in `targets` or `defaults`, a look in `text_styles`, or a rule in `brief`. Then repeat steps 4 and 5.

### Learn from the user's own changes

The best lesson is an edit you made and the user then changed in Final Cut Pro. Ask for the export of their version, and compare it with yours:

```bash
fcp-cli project diff mine.fcpxml theirs.fcpxmld
fcp-cli project diff mine.fcpxml theirs.fcpxmld --json
```

It matches clips by what they show, so it also works after Final Cut Pro has rewritten the file. `measured` and `habits` compare the two as a whole. `changed`, `replaced`, `removed`, and `added` list every clip that differs, and `shifts` shows where the timeline got longer or shorter.

- Look for what happens more than once: all music 5 dB lower is a habit, one moved clip is not.
- Put amounts into `targets`, `defaults`, and `sfx`, and choices into `brief`: what they added, what they removed, and where.
- Ask about a change you cannot explain. Where an older rule and their edit disagree, their edit wins.
- Leave both project files as they are.

To use it without naming it each time, ask the user first, then run `fcp-cli profile use cozy-cooking` for this folder, or add `--global` for everywhere.

## Sharing a profile with everyone

Only when the user wants it included in `fcp-cli`: remove private paths, put the file in `src/fcp_cli/data/profiles/`, add its name to `SHIPPED` in `tests/test_profiles.py`, and run the tests.

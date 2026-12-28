# Profile JSON Schema and Authoring Guide

## Contents
- Where profiles live
- Complete example
- Sections
- Target measures
- Writing effective brief rules

## Where profiles live

| Folder | Scope |
|---|---|
| `~/.config/fcp-cli/profiles/<name>.json` | Everywhere for this macOS user (default recommendation) |
| `.fcp-cli/profiles/<name>.json` | Only inside this working directory and its subdirectories |

Lookup order is local `.fcp-cli/profiles/`, then `~/.config/fcp-cli/profiles/`, then shipped profiles (`chaotic-devlog`, `short-form`, `montage-edit`, `base`). Every profile inherits from `base` unless it sets `"extends"`.

## Complete example

Write only what differs from the parent profile:

```json
{
  "name": "studio-vlog",
  "description": "Clean workshop vlogs: steady B-roll cuts, understated lower-thirds, and warm background music.",
  "when_to_use": "The user wants a workshop, studio, or build vlog in their own style.",
  "project": {"format": "4k", "fps": "24"},
  "story": {"pad": 0.1, "max_pause": 0.45},
  "brief": [
    "Cut to new footage every 3 to 5 seconds, changing picture on the word that names the tool or step.",
    "Use `title.add` with style label once per section; never repeat spoken sentences verbatim on screen.",
    "Push in gently with `motion.zoom_in` on close-up shots that hold longer than 4 seconds. Never use camera shake.",
    "Keep background music around -24 dB under speech and let it swell during tool montages."
  ],
  "targets": {
    "visual_changes_per_min": [12, 20],
    "opening_visual_changes_per_min": [16, 26],
    "titles_per_min": [1, 5],
    "sfx_per_min": [0, 4],
    "music_db": [-26, -22],
    "max_still_seconds": 5
  },
  "defaults": {
    "audio.music_add": {"volume_db": -24, "fade_in": "1.5s", "fade_out": "2s"},
    "title.add": {"style": "label"},
    "clip.card": {"scale": 0.85, "sfx": "pop"}
  },
  "text_styles": {
    "label": {
      "about": "clean lower-left caption",
      "font": "Helvetica Neue",
      "font_face": "Medium",
      "font_size": 52,
      "color": "1 1 1 1",
      "position": [-640, -390],
      "animation": "fade"
    }
  },
  "sfx": {
    "pop": {"files": ["Soft Pop"], "search": "pop", "volume_db": -16}
  },
  "assets": {
    "sfx_dirs": ["~/Movies/Sounds"],
    "media_dirs": ["~/Movies/Assets", "~/Music/Vlog"]
  }
}
```

## Sections

Only `name`, `description`, `when_to_use`, and `brief` are required for a working profile. Inspect shipped sections anytime with `fcp-cli profile show chaotic-devlog --section text_styles` or parameter names with `fcp-cli schema title.add`.

| Section | Type | Purpose |
|---|---|---|
| `name` | string | Lowercase slug matching the filename (`[a-z0-9][a-z0-9_-]*`) |
| `extends` | string | Optional base profile to inherit from (defaults to `base`) |
| `description` | string | One-sentence summary shown by `fcp-cli profile list` |
| `when_to_use` | string | Natural triggers that tell editing skills when to pick this profile |
| `project` | object | Default `format`, `fps`, `audio_rate`, `audio_layout` for `project create` |
| `story` | object | `pad` and `max_pause` (seconds) for cutting voiceover pauses, plus optional `captions` style name |
| `brief` | array | 5 to 12 concrete style rules followed while storyboarding and editing |
| `targets` | object | Expected ranges checked by `project check` and `project levels` |
| `defaults` | object | Per-operation parameter defaults validated against `fcp-cli schema` |
| `text_styles` | object | Named looks for `title.add`; `position` is `[x, y]` pixels from frame center |
| `caption_styles` | object | Named looks for `title.kinetic_captions` |
| `looks` | object | Named effect stacks used by `look.apply` |
| `sfx` | object | Named sound cues (`files` exact preference list, `search` fallback, `volume_db`) |
| `templates` | object | Aliases for user-installed Motion titles/transitions ending with a built-in Final Cut Pro fallback |
| `assets` | object | `sfx_dirs` and `media_dirs` folders searched by filename alone and via `fcp-cli media find` |

## Target measures

Every key in `targets` must be one of the measures checked by `project check` or `project levels`:

- `visual_changes_per_min`: `[low, high]` visible picture changes per minute.
- `opening_visual_changes_per_min`: `[low, high]` picture changes per minute during the first 30 seconds.
- `voice_cuts_per_min`: `[low, high]` main-storyline speech cuts per minute.
- `titles_per_min`: `[low, high]` non-caption titles per minute.
- `sfx_per_min`: `[low, high]` sound effect clips per minute.
- `music_db`: `[low, high]` nominal volume setting in dB for music clips.
- `music_under_speech_db`: `[low, high]` real measured loudness margin (dB) of music below speech from `project levels`.
- `effects_under_speech_db`: `[low, high]` real measured loudness margin (dB) of effects below speech from `project levels`.
- `max_still_seconds`: single number, longest allowed stretch where a still image sits completely static.

Leave out targets that do not matter for the creator's style. With multiple analyzed projects, use `[min, max]`; with only one project, widen by about 30% as a starting range.

## Writing effective brief rules

`brief` steers the edit more than any numeric setting. Write it like notes to a human assistant editor:

- State concrete timing and frequency ("a dry aside once or twice a minute", not "funny text").
- Name exact operations in backticks (such as `clip.card`, `motion.zoom_in`, `audio.drop`) and text styles by their profile name.
- Include explicit taboos ("never use camera shake", "never caption B-roll").
- Ground every rule in what the analyzed projects and contact-sheet previews actually show.

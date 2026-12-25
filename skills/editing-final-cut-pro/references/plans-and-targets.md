# Plans, targets, times, and profiles

## Contents
- Targets
- Times
- Plans
- Profiles
- Recipes
- Large projects

## Targets

| Form | Selects |
|---|---|
| `id:c_004` | One clip. The safest form |
| `@0`, `@-1`, `last` | First and last clip of the main storyline |
| `range:0..3`, `even`, `odd`, `all` | Several clips of the main storyline |
| `lane:1`, `lane:1@0` | Everything on a layer, or its first clip |
| `at:12.5` | The main clip playing at that second |
| `name:voiceover` | Clips whose name contains this |

Operations that change one clip refuse a selection of several and list the ids to choose from.

Lanes: 0 is the main storyline, 1 and up are above it, and negative ones hold sound. Leave `lane` out to get the nearest free one.

## Times

Seconds as `3.5` or `"3.5s"`, `"01:23.5"`, or frames as `"45f"`. Everything is rounded to whole frames of the project.

`clip.blade` counts from the start of the clip. Add `--timeline` to give timeline times:

```bash
fcp-cli clip blade edit.fcpxml id:c_002 12.5 14 --timeline --json
```

## Plans

A plan is a list of steps, or `{"steps": [...]}`. Parameter names are the ones `fcp-cli schema` shows.

- `"as": "hero"` names the clip a step makes. Later steps use `"$hero"` as the target, and `"$hero.start"`, `"$hero.end"`, or `"$hero.end+0.5"` as a time.
- Steps run in order, so a step sees the changes of the ones before it. Put cuts, trims, and speed changes on the main storyline first, because they move everything after them.
- `--dry-run` runs everything without saving.
- `-` as the file name reads the plan from standard input.

```json
{"steps": [
  {"op": "clip.add", "media": "talk.mov", "in": 2, "duration": 8, "audio_role": "dialogue", "as": "talk"},
  {"op": "audio.enhance", "target": "$talk", "voice_isolation": 50},
  {"op": "clip.add", "media": "demo.mov", "as": "demo"},
  {"op": "transition.add", "after": "$talk", "transition": "cross-dissolve", "duration": 0.4},
  {"op": "speed.ramp", "target": "$demo", "segments": [{"src_duration": 2, "rate": 1}, {"src_duration": 6, "rate": 4}, {"src_duration": 2, "rate": 1}]},
  {"op": "audio.music_add", "audio": "song.mp3", "as": "song"},
  {"op": "audio.duck", "music_target": "$song"}
]}
```

## Profiles

A profile fills in settings that were left out, and gives names to looks, text styles, and sounds. What is written in a command or a plan always wins.

```bash
fcp-cli profile list
fcp-cli profile show chaotic-devlog --json
fcp-cli profile use chaotic-devlog edit.fcpxml
fcp-cli title add edit.fcpxml "hm" --at 3 --profile short-form --json
```

The first of these that is set decides: `--profile`, the `FCP_CLI_PROFILE` variable, the project file, the folder, the user account. JSON results show what the profile filled in.

To make a new profile, write a JSON file with only the differences and `"extends": "chaotic-devlog"` in `.fcp-cli/profiles/` or `~/.config/fcp-cli/profiles/`. Check it with `fcp-cli profile show` and its name.

## Recipes

A recipe is a plan with variables, kept for reuse.

```bash
fcp-cli recipe list
fcp-cli recipe run edit.fcpxml talking-head-polish --var main_clip=talk.mov --dry-run --json
```

## Large projects

`project info` shows 60 clips at a time. Narrow it instead of printing everything:

```bash
fcp-cli project info edit.fcpxml --lane 0 --fields id,name,at,duration --limit 0 --json
```

---
name: editing-final-cut-pro
description: Creates, inspects, changes, checks, previews, and imports Final Cut Pro projects (FCPXML files and .fcpxmld bundles) with the fcp-cli command line tool. Use when asked to edit a Final Cut Pro project or timeline, cut or move clips, add titles, captions, effects, transitions, speed changes, music, or sound effects, read an .fcpbundle library, or fix an FCPXML file that does not import.
---

# Editing Final Cut Pro projects

`fcp-cli` changes project files (`.fcpxml`). Final Cut Pro is needed only to import the result. For a complete video in a style, from a voiceover or a song, use the editing-viral-youtube skill instead.

## Workflow

```
- [ ] 1. Read the timeline
- [ ] 2. Look up the operations needed
- [ ] 3. Make the change: one command, or a plan
- [ ] 4. Check and preview; fix and repeat
- [ ] 5. Import when asked
```

**1. Read.** Every clip has an `id`, a `lane`, and a time.

```bash
fcp-cli project info edit.fcpxml --json
fcp-cli project info edit.fcpxml --from 30 --to 45 --json
fcp-cli project preview edit.fcpxml --json
```

A project from Final Cut Pro has to be exported first: File > Export XML. The resulting `.fcpxmld` works everywhere an `.fcpxml` does.

To see what somebody changed in Final Cut Pro, compare their export with the version before it:

```bash
fcp-cli project diff before.fcpxml after.fcpxmld --json
```

**2. Look up.** Do not guess names or units.

```bash
fcp-cli schema
fcp-cli schema title.add sfx.add
```

An operation called `clip.overlay` in a plan is the command `fcp-cli clip overlay`.

**3. Change.** For one or two changes, use commands. For more, write a plan: all steps succeed, or nothing changes.

```bash
fcp-cli title add edit.fcpxml "day one" --at 2 --style lower-third --json
fcp-cli apply edit.fcpxml plan.json --dry-run --json
fcp-cli apply edit.fcpxml plan.json --json
```

```json
[
  {"op": "clip.overlay", "media": "broll.mov", "at": 4, "duration": 3, "as": "shot"},
  {"op": "motion.zoom_to", "target": "$shot", "focus": [0.7, 0.3], "scale": 2},
  {"op": "title.add", "text": "right here", "style": "aside", "at": "$shot.start+0.5"},
  {"op": "sfx.add", "sfx": "whoosh", "at": "$shot.start"}
]
```

**4. Check and preview.** `problem` must be fixed; `style` is advice. `levels` finds speech that music or effects cover; run it after changing sound. Then open the preview picture and look at the changed part.

```bash
fcp-cli project check edit.fcpxml --json
fcp-cli project levels edit.fcpxml --json
fcp-cli project preview edit.fcpxml --from 3 --to 8 --count 8 --json
```

**5. Import** only when asked, because it opens Final Cut Pro and adds to the user's library. If it is not clear which library, ask.

```bash
fcp-cli fcp import edit.fcpxml --library "/path/to/My Library.fcpbundle" --json
```

## Rules that prevent mistakes

- **Never write inside an `.fcpbundle`.** Read it with `fcp-cli fcp inspect-bundle`, and change projects through export and import.
- **Times on the timeline and times in a clip are different.** `at` counts from the start of the timeline for things that are added, and from the start of the clip for things done to a `target`. `fcp-cli schema` says which one an operation uses.
- **Use ids, not positions.** After a cut, `@3` is another clip; `id:c_003` is still the same one.
- **Positions are pixels from the center**, with y going up. A `point` or `focus` is a share of the frame from the top left, 0 to 1.
- **Undo is there:** `fcp-cli project undo edit.fcpxml`. Every saved change can be taken back.
- **Add `--json`** when reading the output in a program. Errors then have a `code`, a `message`, and a `hint` that says what to do.

## When something fails

| Exit code | Meaning | Next step |
|---|---|---|
| 2 | Wrong argument or value | Follow the hint, or read `fcp-cli schema` for that operation |
| 3 | File, clip, effect, or sound not found | The hint lists close matches |
| 4 | The result would be invalid, or the check failed | Nothing was written; fix the step it names |
| 5 | ffmpeg or Final Cut Pro is missing or failed | Tell the user what to install or open |

A failed plan lists every invalid step at once in `details.problems`. Fix all of them, and run the whole plan again.

## References

- Selecting clips, times, plans, profiles, and recipes: [references/plans-and-targets.md](references/plans-and-targets.md)
- Zooms, shake, split screens, titles, and captions: [references/motion-and-titles.md](references/motion-and-titles.md)
- Names of effects, transitions, audio effects, and sounds: [references/effects-and-audio.md](references/effects-and-audio.md)
- How FCPXML works, for files that do not import: [references/fcpxml-concepts.md](references/fcpxml-concepts.md)

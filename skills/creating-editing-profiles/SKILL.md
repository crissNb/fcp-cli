---
name: creating-editing-profiles
description: Creates and adapts personal fcp-cli editing profiles from an existing Final Cut Pro event, exported project XML, .fcpbundle library, or post-edit Final Cut Pro changes. Use when asked to create a profile, learn a creator's editing style from past videos or an FCP event, adapt an existing profile after manual edits in Final Cut Pro, or set up a default style before cutting the next video.
---

# Creating an editing profile

A **profile** is one JSON file that stores a creator's editing style: pacing, text looks, sound levels, effects, folders for sounds and media, and written rules (`brief`). Once saved and activated, `editing-viral-youtube` edits new videos in that style automatically.

## Workflow

Copy this checklist and tick it off:

```
- [ ] 1. Check fcp-cli setup if anything is missing
- [ ] 2. Analyze the existing Final Cut Pro event, projects, or library
- [ ] 3. Preview representative frames to see visual taste
- [ ] 4. Ask one short round of questions for what the files cannot show
- [ ] 5. Write, validate, and activate the profile
- [ ] 6. Hand off to the next video (or test cut)
```

**1. Check setup (only if needed).** If `fcp-cli` is missing a tool or speech model, check what is ready:

```bash
fcp-cli setup --check --json
```

**2. Analyze the existing event or projects.** Real projects beat guesses. Accept whatever the user provides: an exported Final Cut Pro Event (`.fcpxmld`), one or more `.fcpxml` / `.fcpxmld` files, a folder of exports, or a `.fcpbundle` library.

```bash
fcp-cli profile analyze MyEvent.fcpxmld --json
```

- **If given a `.fcpbundle` library:** `profile analyze` inspects it read-only and returns its events and projects. Final Cut Pro libraries store timelines in a private database, so tell the user the exact event or project name to select in Final Cut Pro and ask them to run **File > Export XML**, then analyze the exported `.fcpxmld`.
- **If the event holds several projects:** Look at `projects` and `skipped_projects`. Empty or sub-5-second timelines are skipped automatically. If several finished-looking timelines exist (for example drafts alongside final videos), ask which ones represent their real style and re-run on just those:

```bash
fcp-cli profile analyze MyEvent.fcpxmld --project "Episode 4" --project "Episode 5" --json
```

- **If the user has no past projects yet:** Start from the closest built-in profile (`fcp-cli profile list --json`), build from their answers, and tell them the numbers are starting guesses.

**3. Look at the edit.** Numbers do not show framing, humor, or rhythm. When source media is on disk, render a contact sheet from the opening (and a busier middle part if the video is long) and open the image:

```bash
fcp-cli project preview MyEvent.fcpxmld --project "Episode 4" --from 0 --to 30 --count 16 -o opening.jpg --json
```

**4. Ask only what the files cannot answer.** Keep this to one concise message covering only genuine gaps:

- **Profile name:** Propose a lowercase hyphenated slug from the event or channel name (for example `my-devlogs`).
- **Always / never rules:** Ask what they always do and what they never do (and mention anything the analyzed event shows that contradicts an earlier description).
- **Asset folders:** Confirm any candidate `sfx_dirs` and `media_dirs` discovered by `profile analyze`, or ask where their sounds, songs, and memes live if none were found.
- **Scope:** Ask whether to make this their global default (`--global`) or only for the current folder.

**5. Write, validate, and activate.** Save `NAME.json` in `~/.config/fcp-cli/profiles/` (global, the usual choice) or `.fcp-cli/profiles/` (this folder only). Do not commit personal profiles into a git repository because they hold personal paths and style.

Write only what differs from `base` (or another profile named in `extends`). See [references/profile-schema.md](references/profile-schema.md) for every section, target measure, and how to write strong `brief` rules.

Validate until `profile show` accepts every section, operation, and parameter:

```bash
fcp-cli profile show my-style --json
```

Once validated and confirmed, set it as the active default:

```bash
fcp-cli profile use my-style --global
```

(Omit `--global` to limit the default to the current folder.)

**6. Ready for the next video.** Tell the user their profile is saved and active, summarize the key rules and targets in a few lines, and offer either a 20–30 second test cut on sample footage or moving straight into editing their next video with `editing-viral-youtube`.

## Adapting a profile from Final Cut Pro edits

The best way to sharpen a profile over time is comparing an edit `fcp-cli` built against the version the user changed in Final Cut Pro. Ask them to export their edited timeline (**File > Export XML**) and run:

```bash
fcp-cli project diff mine.fcpxml theirs.fcpxmld --json
```

- Focus on repeated habits in `measured`, `habits`, `changed`, `replaced`, `removed`, and `added` (all music 4 dB quieter is a habit; one shifted clip is not).
- Update numbers in `targets`, `defaults`, and `sfx`, and capture recurring choices in `brief`. Where an older rule and their edit disagree, their edit wins.
- Ask only about changes whose intent is unclear, leave both project files untouched, and re-run `fcp-cli profile show my-style --json` after saving.

## References

- Profile JSON sections, target measures, and writing rules for `brief`: [references/profile-schema.md](references/profile-schema.md)

---
name: editing-viral-youtube
description: Builds complete YouTube, TikTok, Shorts, and Reels edits in Final Cut Pro with fcp-cli style profiles, including fast overedited comedy devlogs, captioned vertical videos, and beat-synced montages. Use when asked to turn a voiceover, talking-head recording, gameplay, or song into a finished video, to match one of these styles or a creator's own saved style, or to make an edit funnier, faster, or more engaging.
---

# Editing videos in a style

A **profile** holds the style: what to do, how much of it, and the looks, sounds, and text. A **storyboard** holds the edit: what is said, what is seen meanwhile, and what happens on which word. `fcp-cli` turns the two into a timeline.

## Choose the profile

```bash
fcp-cli profile list --json
```

This lists the included profiles and the user's own, each with `when_to_use`. If the user names a channel or a style and a profile matches it, use that one. Its file is the `source`. If they want to learn their own style from an existing Final Cut Pro event or finished project first, use the `create-profile` skill (`/create-profile`).

| Asked for | Profile | Built with |
|---|---|---|
| The user's own style, or a profile they name | theirs, from the list | storyboard, unless its `brief` says otherwise |
| Fast, overedited, meme-heavy comedy devlog | `chaotic-devlog` | storyboard |
| Vertical talking video with captions | `short-form` | storyboard |
| Edit or montage led by a song | `montage-edit` | `montage.beat`, see [references/montages.md](references/montages.md) |

If a storyboard style is wanted and there is no recorded voice yet, write the script, say what to record, and stop there. The voice sets every cut.

## Workflow

Copy this checklist and tick it off:

```
- [ ] 1. Read the profile
- [ ] 2. Look at all footage and images
- [ ] 3. Transcribe the voice
- [ ] 4. Write storyboard.json
- [ ] 5. Plan it; fix and repeat until there are no problems
- [ ] 6. Build it
- [ ] 7. Check it; fix the storyboard and rebuild until it passes
- [ ] 8. Preview it, look at the picture, fix and rebuild
- [ ] 9. Report
```

**1. Read the profile.** Its `brief` is the style guide for the whole edit, and `text_styles`, `looks`, and `sfx` are the names to use.

```bash
fcp-cli profile show chaotic-devlog --json
```

**2. Look at the footage.** File names do not say what is in a file. Draw a sheet and open the image, then look closer at the parts worth using.

```bash
fcp-cli media preview broll/run.mov broll/shop.mov --count 6 -o footage.jpg --json
fcp-cli media preview broll/run.mov --from 60 --to 100 --count 16 -o run.jpg --json
```

If the profile has `assets.media_dirs`, look there for the user's own logo, memes, and songs before looking anywhere else. A file in these folders can be used by its name alone.

```bash
fcp-cli media find --json
fcp-cli media find "logo" --json
```

Screen recordings often show the game inside an editor window. Find the game's share of the picture, try it with `--region`, and use the same `region` in the storyboard:

```bash
fcp-cli media preview broll/run.mov --at 70 --region 0.15,0.13,0.68,0.67 -o region.jpg --json
```

**3. Transcribe.** This runs on the computer itself and writes `voiceover.words.json`. Give it names it could mishear.

```bash
fcp-cli media transcribe voiceover.wav --prompt "Unity, Blender, three.js" --json
```

**4. Write the storyboard.** See the next section. Copy `say` from the transcript, not from the script: people change words while recording.

**5. Plan.** This shows when every beat happens and reports all mistakes at once. Read its `notes` too: they point out text that is gone before anyone can read it.

```bash
fcp-cli story plan storyboard.json --profile chaotic-devlog --json
```

**6. Build.** The profile chosen here is stored in the project.

```bash
fcp-cli project create video.fcpxml --name "No brakes" --profile chaotic-devlog --json
fcp-cli story build video.fcpxml storyboard.json --json
```

**7. Check.** `problem` must be fixed. `style` compares the pacing with the profile: change it if it hurts the video, and keep it if there is a reason.

```bash
fcp-cli project check video.fcpxml --json
```

`black_flicker` means that pictures miss each other by a few frames: `fcp-cli clip close-holes video.fcpxml` closes all of them.

Then check the sound. This reads the files themselves and lists every place where music or an effect covers the voice, with the volume that solves it.

```bash
fcp-cli project levels video.fcpxml --json
```

After changing the storyboard, build again with `--replace`. Without it, the new version is added after the old one.

```bash
fcp-cli story build video.fcpxml storyboard.json --replace --json
```

**8. Preview.** Open the picture and go through every frame. Use `--from` and `--to` for a closer look at fast parts.

```bash
fcp-cli project preview video.fcpxml --count 24 --json
fcp-cli project preview video.fcpxml --from 12 --to 16 --count 8 -o closer.jpg --json
```

Look for: shots that run into something else before they end, editor panels or black bars, text over faces or other text, arrows that miss, a picture that does not fit the words, and the same kind of shot many times in a row. The preview cannot draw transitions and most effects; it lists those.

**9. Report.** Say how long the video is and what the check measured. List the jokes and on-screen text that were not in the script, because they speak in the user's name. Import only when asked: `fcp-cli fcp import video.fcpxml`. If the user changes the edit in Final Cut Pro afterwards, their export teaches the profile for next time: `fcp-cli project diff video.fcpxml theirs.fcpxmld`.

## Storyboard

A beat is one thing to look at, usually one sentence or half of one. `show` stays on screen until another beat has `show`. `on` ties a step to the moment a word is spoken.

```json
{
  "voice": "voiceover.wav",
  "words": "voiceover.words.json",
  "music": [{"file": "music/calm.mp3"}, {"file": "music/chase.mp3", "from_beat": "car"}],
  "beats": [
    {"say": "Most racing games have brakes.",
     "show": {"op": "clip.overlay", "media": "broll/run.mov", "in": 70, "region": [0.15, 0.13, 0.68, 0.67]}},
    {"say": "I left them out of this.",
     "show": {"op": "clip.overlay", "media": "broll/run.mov", "in": 88, "region": [0.15, 0.13, 0.68, 0.67]},
     "text": {"text": "(it took 40 tries)", "style": "aside", "on": "this"},
     "do": [{"op": "motion.zoom_punch", "on": "this"}]},
    {"say": "So why would anyone do that?", "show": null,
     "text": {"op": "title.build", "text": "So why would anyone do that?"}},
    {"say": "It began with a car.", "id": "car", "chapter": "Chapter 1", "subtitle": "The car",
     "show": {"op": "clip.card", "media": "shots/car.png", "background": "white"},
     "do": [{"op": "callout.add", "point": [0.6, 0.4], "on": "car"}]},
    {"pause": 1.0, "do": [{"op": "gag.meme", "media": "shots/stare.png"}]}
  ]
}
```

All keys: `fcp-cli story schema`. All operations: `fcp-cli schema`, and `fcp-cli schema gag.freeze` for one of them.

## Choosing well

- **Show the thing that is named, on the word that names it.** Cut to it with `on`, or start a new beat there.
- **Pick a moment that lasts.** A shot starts at `in` and plays until the next picture. Look at the seconds after `in` too, or it may run into a menu, a loading screen, or black.
- **Vary the kind of shot**: full-screen gameplay, a framed card, a meme alone on black, words alone on black, a code zoom.
- **Let the joke be the contrast.** One full stop after a fast run is funnier than a tenth effect. Shake, flash, and smash zoom belong to the two or three biggest moments of a minute.
- **On-screen text adds something the voice does not say.** Repeat the voice only for a key sentence (`title.build`) or when the profile captions everything.
- **Leave a beat plain when nothing calls for an effect.** Most beats in a good edit are a well-chosen picture and a clean cut.

## References

- Storyboard patterns for jokes, code, comparisons, counters, comment stacks, and talking heads: [references/storyboards.md](references/storyboards.md)
- Music-led edits and montages: [references/montages.md](references/montages.md)
- Which operation makes a named effect, such as a velocity edit, J-cut, or record scratch: [references/techniques.md](references/techniques.md)
- Pacing numbers, hooks, and holding attention: [references/pacing-and-retention.md](references/pacing-and-retention.md)
- Sound effects, music, and loudness: [references/sound-design-and-mix.md](references/sound-design-and-mix.md)

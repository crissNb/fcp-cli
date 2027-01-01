# Named techniques and the operations that make them

Look up parameters with `fcp-cli schema`, for example `fcp-cli schema gag.smash_zoom speed.velocity`.

## Contents
- Cuts and pacing
- Camera moves
- Comedy
- Words and graphics
- Looks
- Sound

## Cuts and pacing

| Asked for | Operation |
|---|---|
| Jump cuts, no dead air | a storyboard does this; for a clip already in a project, `viral.jump_cut` |
| J-cut, L-cut | `clip.jcut`, `clip.lcut` |
| B-roll over the voice | `clip.overlay`, or `show` in a storyboard |
| Several quick shots in a row | `clip.storyline` with a short `clip_duration` |
| Cut on the beat | `montage.beat` |
| Velocity edit | `speed.velocity` |
| Speed ramp | `speed.ramp` |
| Timelapse, fast-forward | `speed.set`, `viral.speed_whoosh` |
| Whip, slide, or flash transition | `transition.add` |

## Camera moves

| Asked for | Operation |
|---|---|
| Punch-in on a word | `motion.zoom_punch` |
| Zoom into a detail or a line of code and stay | `motion.zoom_to` |
| Slow push-in | `motion.zoom_in` |
| Movement on a still | `motion.ken_burns`, `motion.drift` |
| Screen shake | `motion.shake` with style `impact`, `handheld`, or `earthquake` |
| Whip pan | `motion.whip_pan` |
| Picture-in-picture, split screen | `motion.pip` |

## Comedy

| Asked for | Operation |
|---|---|
| Smash zoom in steps, with booms | `gag.smash_zoom` |
| "Yep, that's me" freeze | `gag.freeze` |
| Rewind | `gag.rewind` |
| Slow-motion replay | `gag.replay` |
| Sad black-and-white zoom | `gag.dramatic_zoom` |
| Music stops, awkward silence | `audio.drop` |
| Record scratch | `sfx.add` with sound `record-scratch` |
| Meme pop-in | `gag.meme` |
| Pile of comments or tweets | `gag.card_stack` |
| Nerd voice | `fast_talk` in a storyboard, or `gag.fast_talk` |
| Bleep with pixels | `viral.censor_bleep` |
| Deep-fried image | `look.apply` with `deep-fried` |
| Everything at once, for the biggest moment | `viral.punch_moment` |

## Words and graphics

| Asked for | Operation |
|---|---|
| Sentence that grows as it is spoken | `title.build` |
| Word-by-word captions | `captions` in a storyboard, or `title.kinetic_captions` |
| Closed captions from a file | `title.import_srt` |
| Racing number | `title.counter` |
| Chapter card and YouTube chapter | `title.chapter_card`, or `chapter` in a storyboard |
| Red arrow, ring, or box | `callout.add` |
| Side by side with labels | `clip.compare` |
| Image or clip framed on a plain color | `clip.card` |
| Document, prompt, or diagram in a pane over blurred footage | `clip.pane` |
| Vertical frame filled with blur | `look.blur_background` |
| Cut-out presenter | `fx.video.add` with `keyer` on green-screen footage, then `motion.pip` |

Cutting out a person without a green screen has to be done in Final Cut Pro (Magnetic Mask).

## Looks

`look.apply` takes a name from `fcp-cli profile show --section looks`: flashbacks, tape, security camera, night vision, noir, comic, manga, dream, horror, fisheye, and more. For a single effect, use `fx.video.add`.

## Sound

`sfx.add` takes a cue from the profile (`fcp-cli profile show --section sfx`), a search such as `metal hit`, or a file. Telephone, radio, robot, and cathedral voices: `fx.audio.add`.

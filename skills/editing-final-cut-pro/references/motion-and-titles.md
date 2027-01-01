# Movement, titles, and captions

## Contents
- Moving and zooming
- Regions and framing
- Titles
- Captions

## Moving and zooming

| Operation | Use |
|---|---|
| `motion.transform` | Set position, size, rotation, opacity, or crop, without movement |
| `motion.zoom_punch` | Quick bump on a word |
| `motion.zoom_to` | Go to a detail and stay; `hold` returns afterwards |
| `motion.zoom_in`, `motion.zoom_out` | Slow, over the whole clip |
| `motion.ken_burns` | Pan and zoom across a still |
| `motion.shake` | `subtle`, `handheld`, `impact`, `earthquake`, `rage` |
| `motion.pop_in`, `motion.slide` | Entrances and exits |
| `motion.whip_pan` | Fast slide with blur |
| `motion.drift` | Keeps a still from looking frozen |
| `motion.pip` | Corners, halves, and a centered card |
| `motion.keyframe` | Anything else, by hand |

Movements can be stacked on one clip: a drift keeps an earlier pop-in, and a shake keeps a zoom. Zoom sizes multiply the clip's own size.

```bash
fcp-cli motion zoom-to edit.fcpxml id:c_005 --focus 0.72,0.31 --scale 2.5 --at 0.6 --json
fcp-cli motion pip edit.fcpxml id:c_006 --layout bottom-right --json
```

## Regions and framing

`region` shows only a part of the picture, enlarged to the frame: `left,top,right,bottom` as shares from the top left. Use it for screen recordings with panels around the interesting part. `clip.overlay`, `clip.card`, `clip.pane`, `clip.compare`, `clip.storyline`, and `montage.beat` take it. For a clip that is already on the timeline, such as a recording with live commentary, set it with `motion.transform`.

Menu bar, dock, title bar, and status bar never belong in a finished video: cut them off, and go closer to the panel that is being talked about.

```bash
fcp-cli media preview recording.mov --at 12 --region 0.15,0.13,0.68,0.67 -o region.jpg --json
fcp-cli clip overlay edit.fcpxml recording.mov --at 4 --duration 3 --in 12 --region 0.15,0.13,0.68,0.67 --json
fcp-cli motion transform edit.fcpxml @4 --region 0,0.06,0.91,0.97 --json
```

`clip.pane` shows a document, prompt, or diagram in a plain pane over blurred footage. It blurs the shot on screen, or the footage named with `behind`:

```bash
fcp-cli clip pane edit.fcpxml notes.png --at 4 --duration 3 --behind gameplay.mov --behind-in 30 --json
```

For horizontal footage in a vertical project, `look.blur_background` fills the bars, and `clip.add` with `conform` set to `fill` crops the sides away.

## Titles

`style` picks a named text style of the profile; other parameters override parts of it. Without `duration`, a title stays long enough to be read.

```bash
fcp-cli profile show --section text_styles
fcp-cli title add edit.fcpxml "wait, what?" --at 4.2 --style caption --animation slam --json
fcp-cli title build edit.fcpxml "Let's talk about sounds" --at 6 --every 0.25 --json
fcp-cli title counter edit.fcpxml 1000000 --at 8 --label "server bill" --prefix '$' --json
```

Titles made with a Motion template take its own parameters through `--param`. `fcp-cli catalog inspect title lower-third --json` lists them.

## Captions

Word timings come from `fcp-cli media transcribe`, which counts from the start of the recording. If the recording does not start at 0 on the timeline, or was cut, build the edit as a storyboard, which keeps the captions in step.

```bash
fcp-cli media transcribe talk.mov --json
fcp-cli title kinetic-captions edit.fcpxml talk.words.json --style minimal --words 3 --json
```

For closed captions that viewers can switch off, use `title.import_srt`.

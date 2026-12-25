# Montages and music edits

Use this for edits led by a song: TikTok edits, gaming, sports, and car montages, AMVs. The song decides every cut.

```
- [ ] 1. Listen by numbers: find the beats and the drop
- [ ] 2. Look at the clips; note the best moment of each
- [ ] 3. Order them so the best one falls on the drop
- [ ] 4. Build with montage.beat
- [ ] 5. Preview, then add at most two or three accents by hand
- [ ] 6. Grade everything the same way
```

**1. The song.** Pick a `music_in` that puts the drop 5 to 10 seconds in.

```bash
fcp-cli media beats song.mp3 --json
```

If `confidence` is low, the song has no steady beat. Use `fcp-cli media peaks song.mp3 --json` and cut by hand on the loud moments.

**2. The clips.** `in` is where a shot starts in its file, so put it just before the action.

```bash
fcp-cli media preview a.mov b.mov c.mov --count 8 -o clips.jpg --json
```

**3 and 4. Build.** Save this as `montage.json`. If `shots` is higher than the number of files, the files are used again, each time from a later moment.

```json
[
  {"op": "montage.beat", "media": [{"file": "a.mov", "in": 3.2}, {"file": "b.mov", "in": 10, "region": [0.15, 0.13, 0.68, 0.67]}, {"file": "c.mov", "in": 1}],
   "music": "song.mp3", "music_in": 24, "shots": 18, "beats_per_cut": [2, 2, 1, 1], "after_drop": 1},
  {"op": "title.add", "text": "RUN", "style": "big-word", "at": 0.2, "duration": 0.5},
  {"op": "look.apply", "target": "all", "look": "cinematic"}
]
```

```bash
fcp-cli project create montage.fcpxml --name "Montage" --profile montage-edit --json
fcp-cli apply montage.fcpxml montage.json --json
fcp-cli project check montage.fcpxml --json
fcp-cli project preview montage.fcpxml --count 24 --json
```

To change the order or the song, delete nothing by hand: run `fcp-cli project undo montage.fcpxml`, change `montage.json`, and apply it again.

**5. Accents.** `montage.beat` already ramps speed and hits the drop. Add single effects to the shots that deserve them:

| Effect | Operation |
|---|---|
| Rush into a hit, glide on it | `speed.velocity` |
| Bump on the beat | `motion.beat_pulse` with a scale near 1.05 |
| Leave fast, arrive the same way | `motion.whip_pan` |
| Hit | `generator.flash`, `motion.shake`, `motion.zoom_punch` |
| Break-up | `look.apply` with `glitch` or `trippy` |

Slow motion is smooth only if the footage was filmed at 60 frames per second or more; `fcp-cli media probe a.mov --json` tells.

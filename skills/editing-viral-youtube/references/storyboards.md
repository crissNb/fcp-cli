# Storyboard patterns

## Contents
- Timing
- Pictures
- Words on screen
- Comedy
- Explaining things
- Talking heads and vertical video
- Problems and fixes

Every example is a complete storyboard with the voice's words left in `voiceover.words.json`.

## Timing

- `say` finds the words in the recording, searching on from the previous beat. Words between two beats are left out of the video, which is how mistakes and tangents are removed.
- If a sentence was recorded several times, the last take is used and noted. `"take": 1` picks the first.
- `"pause": 1.2` adds silence. `"in": 12.4, "out": 15.0` takes a piece of the recording by time.
- `on` accepts a word, `"word#2"` for its second use in the beat, or seconds into the beat.
- `fast_talk` speeds up the beat's voice and raises its pitch.
- Pauses inside a beat are cut automatically. `--max-pause` and `--pad` on `story plan` and `story build` change how tightly.

## Pictures

`show` takes a path, or any operation that puts a picture on screen. `null` removes the picture. Leave `show` out to keep the previous one.

```json
{
  "voice": "voiceover.wav",
  "words": "voiceover.words.json",
  "beats": [
    {"say": "This is the first version.", "show": {"op": "clip.card", "media": "shots/v1.png"}},
    {"say": "Then I tried three others.",
     "show": {"op": "clip.storyline", "media": ["shots/v2.png", "shots/v3.png", "shots/v4.png"], "clip_duration": 0.6}},
    {"say": "And this one finally worked.",
     "show": {"op": "clip.overlay", "media": "broll/final.mov", "in": 12},
     "do": [{"op": "motion.zoom_to", "focus": [0.6, 0.35], "scale": 1.6, "on": "finally"}]}
  ]
}
```

## Words on screen

Use the profile's `text_styles` names. `text` as a plain string uses the default style.

```json
{
  "voice": "voiceover.wav",
  "words": "voiceover.words.json",
  "beats": [
    {"say": "Unity handles all of this for you.", "show": "broll/unity.mov",
     "text": {"text": "most of the time", "style": "footnote", "on": "all"}},
    {"say": "Let's talk about gravity.", "show": null, "text": {"op": "title.build", "text": "Let's talk about gravity."}},
    {"say": "Both of these have the same mass.", "show": "broll/fall.mov",
     "text": {"text": "the feather would like a word", "style": "aside", "on": "mass"}}
  ]
}
```

## Comedy

Fast run, full stop, deadpan line, carry on:

```json
{
  "voice": "voiceover.wav",
  "words": "voiceover.words.json",
  "music": ["music/synth.mp3"],
  "beats": [
    {"say": "So I posted it online.", "show": "broll/game.mov",
     "do": [{"op": "motion.shake", "style": "handheld"}]},
    {"say": "People had some thoughts.",
     "show": {"op": "gag.card_stack", "media": ["shots/c1.png", "shots/c2.png", "shots/c3.png"], "background": "white"}},
    {"pause": 0.9, "do": [{"op": "gag.smash_zoom", "focus": [0.5, 0.4]}]},
    {"say": "I am fine.", "show": null, "do": [{"op": "audio.drop", "duration": 1.6}],
     "text": {"text": "he was not fine", "style": "aside"}},
    {"say": "Three days later I had a million views.", "show": "broll/game.mov",
     "do": [{"op": "title.counter", "to": 1000000, "label": "views", "on": "million", "duration": 1.2, "hold": 0.8}]}
  ]
}
```

More one-step jokes: `gag.freeze` ("yep, that's me"), `gag.rewind` ("let's go back"), `gag.replay`, `gag.dramatic_zoom` (mock tragedy), `gag.meme`, `viral.censor_bleep`, and `look.apply` with `sad`, `deep-fried`, `security-cam`, or `flashback`.

## Explaining things

```json
{
  "voice": "voiceover.wav",
  "words": "voiceover.words.json",
  "beats": [
    {"say": "There are two ways to push an object.",
     "show": {"op": "clip.compare", "media": ["broll/force.mov", "broll/velocity.mov"], "labels": ["Force", "VelocityChange"]}},
    {"say": "Here is the whole script.", "show": {"op": "clip.card", "media": "shots/code.png"}},
    {"say": "This line does all the work.",
     "do": [{"op": "motion.zoom_to", "target": "$show", "focus": [0.35, 0.6], "scale": 2.4, "on": "line"},
            {"op": "callout.add", "point": [0.5, 0.5], "kind": "box", "on": "work"}]}
  ]
}
```

`callout.add` points at a place in the frame as it looks after the zoom.

## Talking heads and vertical video

Use the video itself as `voice`: its picture is on the main storyline, so it shows whenever `show` is `null`. In the `short-form` profile, captions are on and pauses are cut harder.

```json
{
  "voice": "talk.mov",
  "words": "talk.words.json",
  "captions": "minimal",
  "beats": [
    {"say": "This jump took me two weeks.", "do": [{"op": "motion.zoom_punch", "on": "weeks"}]},
    {"say": "Look at how it started.", "show": {"op": "viral.broll_insert", "media": "broll/old.mov"}},
    {"say": "And look at it now.", "show": "broll/new.mov"}
  ]
}
```

## Problems and fixes

| Reported | Do this |
|---|---|
| `words_not_found` | Copy the words from the transcript; the hint shows the closest match |
| `out_of_order` | Put the beats in the order of the recording, or take that piece with `in` and `out` |
| `unknown_key` | `fcp-cli story schema` lists the keys |
| `file_not_found` | Paths are relative to the storyboard file |
| A note that words were heard differently | Usually fine; check that the right sentence was matched |
| Two versions one after the other | Build with `--replace` |

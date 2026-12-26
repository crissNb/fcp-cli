# Sound and mix

## Levels

The profile sets these; change them only for a reason. Values are the clip's volume setting, not measured loudness.

| Sound | chaotic-devlog | montage-edit |
|---|---|---|
| Voice | +6 dB with a compressor and a limiter | – |
| Music | about -20 dB, under the voice | -12 to 0 dB, it leads |

A setting says little about how loud a file is: a quiet recording at 0 dB can be inaudible, and a loud effect at -9 dB can cover a sentence. So let `audio.music_add` measure the song and choose the volume, with `loudness` instead of `volume_db`: about 12 to 20 LUFS under the voice.

```bash
fcp-cli audio music-add video.fcpxml song.mp3 --at 0 --loudness -30 --json
fcp-cli project levels video.fcpxml --json
```

`project levels` adds up every clip at its place and volume. `speech_covered` names the clip that is too loud, when, and a volume that solves it. `music_inaudible` is a song nobody will hear. Speech is every clip with the role dialogue, which is also the role of clips without one. Final Cut Pro gives that role to every file dropped on a timeline, songs too. A sound that runs quietly under a voice is therefore counted as music or an effect, and `project check` names it; `audio.role` corrects it for good.

Measure sources before mixing: `fcp-cli media loudness voiceover.wav --json`. YouTube turns loud videos down to about -14 LUFS and leaves quiet ones quiet. Final Cut Pro's meters have the last word after export.

## What gets a sound

| On screen | Cue |
|---|---|
| Something appears | `pop`, `click` |
| Something moves fast | `whoosh`, `big-whoosh` |
| Reveal, zoom punch | `impact`, `boom` |
| Before a reveal | `riser`, `suspense` |
| Right, wrong | `ding`, `success`, `error`, `fail` |
| New chapter | `chapter` |
| Going back in time | `rewind`, `record-scratch` |
| Money, progress | `money`, `coin` |

The profile's full list: `fcp-cli profile show --section sfx`. Others: `fcp-cli sfx search "glass break"`.

Operations such as `callout.add`, `gag.meme`, and `title.counter` bring their own sound; `"sfx": null` turns it off. Two sounds on the same moment blur together, so keep one.

## Music

- List songs in the storyboard's `music` and change them with `from_beat` when the subject changes.
- `audio.drop` silences all music for a moment. It is the strongest sound effect there is, so use it before a punchline or a reveal, not every minute.
- Look for songs in the user's own folders first: `fcp-cli media find --json` lists the `media_dirs` of the profile.
- The song has to be licensed for the platform. Ask if it is not clear where a file came from.

## Fixing a voice

```bash
fcp-cli audio enhance video.fcpxml name:voiceover --voice-isolation 50 --noise-reduction 20 --json
fcp-cli audio voice video.fcpxml all --json
fcp-cli audio duck video.fcpxml lane:-10@0 --dialogue all --json
```

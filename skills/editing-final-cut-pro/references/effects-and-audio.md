# Effects, transitions, audio effects, and sounds

These short names always work. Everything else that is installed can be used by its own name; search with:

```bash
fcp-cli catalog list --type video --query glow --json
fcp-cli catalog inspect transition zoom --json
```

## Contents
- Video effects
- Transitions
- Audio effects
- Voices and rooms
- Sounds

## Video effects

`fx.video.add`, and `fx.video.masked` for a part of the picture. For a finished combination, use `look.apply`.

- Blur: `gaussian-blur`, `directional-blur`, `zoom-blur`, `radial-blur`, `circle-blur`, `channel-blur`, `defocus`, `soft-focus`, `sharpen`, `unsharp-mask`
- Broken and old: `bad-tv`, `bad-film`, `add-noise`, `camcorder`, `security`, `super-8mm`, `film-grain`, `aged-film`, `halftone`, `posterize`, `comic`, `cartoon`
- Distortion: `earthquake`, `handheld`, `prism`, `chromatic`, `fisheye`, `bulge`, `twirl`, `wave`, `underwater`, `mirror`, `tile`, `kaleidoscope`, `trails`, `echo`, `visual-echo`, `strobe`, `flipped`
- Light and color: `vignette`, `glow`, `outer-glow`, `bloom`, `aura`, `light-rays`, `lens-flare`, `flashing`, `quick-flash`, `dazzle`, `streaks`, `black-and-white`, `noir`, `sepia`, `teal-orange`, `night-vision`, `crisp-contrast`, `vibrancy`, `hue-saturation`, `colorize`, `tint`, `color-balance`, `levels`, `bleach-bypass`, `dream`, `sci-fi`, `x-ray`
- Useful: `pixelate`, `border`, `drop-shadow`, `letterbox`, `timecode`, `circle-mask`, `vignette-mask`, `keyer`, `luma-keyer`, `invert`, `threshold`

## Transitions

`transition.add` works between clips of the main storyline, and `clip.storyline` between connected shots. Both clips need spare footage beyond the cut; clips are shortened slightly when there is none.

- Plain: `cross-dissolve`, `dip-to-color`, `fade-to-black`, `cross-blur`, `cross-zoom`
- Movement: `slide`, `push`, `spin-slide`, `cube`, `swap`, `drop-in`, `flip`, `rotate`, `scale`, `zoom`, `slam`, `smear`, `organic-zoom`
- Light and noise: `flash`, `flash-color-cut`, `static`, `light-sweep`, `lens-flare`, `bloom`, `organic-flash`, `earthquake`
- Wipes: `band-wipe`, `center-wipe`, `checker-wipe`, `clock-wipe`, `edge-wipe`

## Audio effects

`fx.audio.add` takes these.

- Level and tone: `compressor`, `limiter`, `multipressor`, `deesser`, `channel-eq`, `graphic-eq`, `exciter`, `hipass`, `lowpass`, `bandpass`
- Room and time: `reverb`, `delay`, `stereo-delay`
- Voice: `pitch-shifter`, `vocal-transformer`, `pitch-correction`, `ringshifter`
- Dirt and movement: `bitcrusher`, `distortion`, `overdrive`, `chorus`, `flanger`, `phaser`, `tremolo`, `autofilter`

## Voices and rooms

`fx.audio.add` also takes Final Cut Pro's ready-made presets: `telephone`, `walkie-talkie`, `car-radio`, `shortwave-radio`, `television`, `muffled`, `robot`, `monster`, `helium`, `alien`, `cathedral`, `large-room`, `small-room`, and `spaceship`.

## Sounds

`sfx.add` takes a cue of the profile, a search, or a file. The sounds are the ones that come with Final Cut Pro, plus folders added by the user.

- Searches that find something: `whoosh`, `pop`, `impact`, `boom`, `riser`, `glitch`, `ding`, `bell`, `click`, `comedy`, `cartoon`, `horror`, `bleep`

To add folders, set `FCP_CLI_SFX_DIRS` (separated by colons), or write `{"sfx_dirs": ["/path/to/sounds"]}` in `~/.config/fcp-cli/config.json`.

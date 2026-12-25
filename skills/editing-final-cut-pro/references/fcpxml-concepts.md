# How FCPXML works

Needed only for reading or repairing a file by hand. `fcp-cli` follows all of these rules by itself.

## Rational Time & Frame Snapping
- FCPXML encodes times as rational seconds ending in `s` (`0s`, `5s`, `1001/30000s`, `1/60s`).
- `fcp-cli` computes with `fractions.Fraction` and snaps offsets/durations to exact sequence `frameDuration` multiples to prevent drift.
- Input parser accepts `"5s"`, `"12.5s"`, `"1001/30000s"`, `"24f"`, `"500ms"`, `"2m"`, `"MM:SS.mmm"`, and `"HH:MM:SS:FF"`.

## Local Timeline Origin (`start`)
- Every clip with source trim `start = S` has a local timeline spanning `[S, S + duration]`.
- Anchored children (`offset`), `<keyframe time="...">`, and `<marker start="...">` are stored in **local clip time**, NOT `0s`-based time.
- When overlaying at timeline time `T` onto a parent clip `(timeline_offset=P, start=S)`:
  `child.offset = S + (T - P)`.
- `fcp-cli` handles this conversion automatically.

## Lanes
- `lane="0"` (default): primary storyline spine.
- `lane > 0`: pictures and text above it. Two clips on one lane cannot overlap in time; `fcp-cli` takes the nearest free lane.
- `lane < 0`: sound below it. Music goes to `-10` unless told otherwise.

## Strict DTD Rules (FCPXML 1.11–1.15)
- `<import-options>` must appear before `<resources>` with `<option key="..." value="..."/>`.
- `<asset>` never carries `src`; file URIs belong only on `<media-rep kind="original-media" src="file:///..."/>`.
- `<adjust-volume>` allows only `<param>` children — `<fadeIn>`, `<fadeOut>`, and `<keyframeAnimation>` must live inside `<param name="amount">`.
- `<video>` and `<audio>` do **not** allow `<metadata>` children. `fcp-cli` tags persistent `com.fcpcli.id` metadata only on DTD-permitted elements (`asset-clip`, `clip`, `ref-clip`, `sync-clip`, `mc-clip`, `title`, `gap`).
- `sequence/@audioRate` uses `%audioHz` tokens (`32k`, `44.1k`, `48k`, `88.2k`, `96k`, `176.4k`, `192k`), while `asset/@audioRate` uses integer Hz (`48000`, `44100`).
- Every XML `id` (`r1`, `ts1`, etc.) must be globally unique and begin with a letter.

## `<timeMap>` Retiming & Transition Handles
- Constant speed `rate` emits linear `<timept>` pairs and scales `start`/`duration` proportionally, rippling subsequent spine clip offsets.
- Variable speed ramps emit strictly ascending `time` points with `interp="smooth2"` and `inTime`/`outTime` handles on interior control points.
- Freeze frames repeat the same source `value` across `[t, t + hold]`.
- Transitions sit centered between adjacent spine clips (`offset = cut - duration/2`). `transition add` automatically trims insufficient leading/trailing handles on `asset-clip` neighbors when `duration` permits.

## Position and Size Units
- Positions are a percentage of the frame's height on both axes: `50 0` is 540 pixels to the right in a 1080-line project. `fcp-cli` takes and shows pixels.
- Crop values are a percentage of the source's height, also for left and right.
- Rotation is in degrees, counterclockwise.

## Safe Import into `.fcpbundle` Libraries
- Never mutate `.fcpbundle` SQLite files directly.
- `fcp-cli fcp import` writes a validated temp XML with `<import-options>` (`copy assets=0|1`, `library location=file:///.../`, `suppress warnings=1|0`), removes any stale `<library location="...">` attribute, and opens it via `open -a "Final Cut Pro"`.
- Re-importing assets that already exist in another event of the same library lets Final Cut Pro deduplicate them automatically at the library level.

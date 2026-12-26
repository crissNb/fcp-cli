"""Build an edit from a storyboard: a recorded voice plus a list of beats.

The voice runs down the main storyline with its pauses removed. Pictures, text,
sounds, and jokes are connected above and below it, placed by the words they
belong to rather than by timestamps.
"""

from __future__ import annotations

from difflib import SequenceMatcher
import json
from pathlib import Path
import re
from typing import Any

from fcp_cli.core.document import FCPDocument
from fcp_cli.core.errors import FcpCliError, NotFoundError, describe_error, suggest
from fcp_cli.core.media import named_media, probe_media
from fcp_cli.core.selectors import ResolvedClip, collect_clips, resolve_one
from fcp_cli.core.timecode import RationalTime
from fcp_cli.ops.batch_ops import PLACEHOLDER, fill_refs, find_refs, primary_id
from fcp_cli.ops.registry import Op, bind, call_op, find_op
from fcp_cli import profiles
from fcp_cli.ops.speed_ops import set_speed
from fcp_cli.ops.timeline_ops import add_clip, insert_gap
from fcp_cli.ops.title_ops import load_words

STORY_KEYS = {
    "voice": "recorded voice, or talking-head video",
    "words": "word timings: a .json or .srt file, or a list of {word, start, end}",
    "beats": "list of beats, in order",
    "music": "list of {file, in, from_beat, loudness or volume_db}",
    "captions": "caption style name, or null for none (default: the profile's choice)",
}
BEAT_KEYS = {
    "id": "name, for music's from_beat",
    "say": "the words spoken in this beat, found in the recording",
    "in": "start in the recording, instead of say",
    "out": "end in the recording, instead of say",
    "take": "which take to use when the words were recorded more than once, 1 is first",
    "pause": "seconds without voice, instead of say",
    "fast_talk": "speed for this beat's voice, with the pitch raised",
    "chapter": "chapter card shown before this beat",
    "subtitle": "second line of the chapter card",
    "show": "picture for this beat and the following ones: a path, an operation object, or null for nothing",
    "text": "words on screen: a string or an object with title.add parameters",
    "do": "list of operations; each may have on: a spoken word or seconds into the beat",
    "note": "ignored; for your own planning",
}
MUSIC_KEYS = {"file": "", "in": "", "from_beat": "", "volume_db": "", "fade_in": "", "fade_out": ""}
# These move the voice, so pictures placed for later beats would no longer line up.
MOVES_THE_VOICE = {"clip.add", "clip.gap", "clip.open_time", "clip.remove", "clip.reorder", "clip.duplicate", "clip.trim",
                   "clip.compound", "montage.beat", "viral.montage", "viral.jump_cut", "viral.speed_whoosh"}
STORY_DEFAULTS: dict[str, Any] = {"pad": 0.08, "max_pause": 0.35, "captions": None}
RETAKE_GAP = 20.0  # seconds; the same sentence again within this time is another take


def _token(word: str) -> str:
    return re.sub(r"[^\w]+", "", word.lower().replace("’", "'").replace("'", ""))


def _tokens(text: str) -> list[str]:
    return [t for t in (_token(w) for w in text.split()) if t]


class _Script:
    """Finds spoken text in the recording."""

    def __init__(self, words: list[dict[str, Any]]) -> None:
        self.words = [w for w in words if _token(w["word"])]
        self.tokens = [_token(w["word"]) for w in self.words]
        self.cursor = 0

    def find(self, text: str, take: int | None) -> tuple[int, int, str | None]:
        """Return ``(first word, last word + 1, note)``, searching on from the last beat."""
        want = _tokens(text)
        if not want:
            raise FcpCliError("say has no words")
        n = len(want)
        hits = [i for i in range(self.cursor, len(self.tokens) - n + 1) if self.tokens[i : i + n] == want]
        note = None
        if hits:
            takes = [hits[0]]
            for i in hits[1:]:
                if n >= 3 and self.words[i]["start"] - self.words[takes[-1] + n - 1]["end"] < RETAKE_GAP:
                    takes.append(i)
            if take is not None and not 1 <= take <= len(takes):
                raise FcpCliError(f"take {take} does not exist; {text!r} was recorded {len(takes)} time(s)")
            first = takes[(take or len(takes)) - 1]
            if len(takes) > 1 and take is None:
                note = f"recorded {len(takes)} times; used the last take"
            last = first + n
        else:
            earlier = [i for i in range(self.cursor) if self.tokens[i : i + n] == want]
            if earlier:
                raise FcpCliError(
                    f"These words come before the previous beat in the recording: {text!r}",
                    code="out_of_order",
                    hint=f"They are at {self.words[earlier[-1]]['start']:.1f}s. Put beats in the order of the recording, or point there with in and out.",
                )
            first, last, score = self._closest(want)
            if score < 0.72:
                near = f"Closest, at {self.words[first]['start']:.1f}s: {' '.join(w['word'] for w in self.words[first:last])!r}. " if score else ""
                raise NotFoundError(
                    f"These words are not in the recording after the previous beat: {text!r}",
                    code="words_not_found",
                    hint=near + "Copy the words from the transcript, or use in and out times.",
                )
            note = f"heard as {' '.join(w['word'] for w in self.words[first:last])!r}"
        self.cursor = last
        return first, last, note

    def _closest(self, want: list[str]) -> tuple[int, int, float]:
        n, bag = len(want), set(want)
        best = (self.cursor, min(self.cursor + n, len(self.tokens)), 0.0)
        matcher = SequenceMatcher(autojunk=False)
        matcher.set_seq2(want)
        for i in range(self.cursor, min(len(self.tokens), self.cursor + 1500)):
            window = self.tokens[i : i + n]
            # Cheap test first: comparing every window in full is slow on a long recording.
            if len(bag & set(window)) < max(1, len(bag) // 3):
                continue
            for size in {n, n - 1, n + 1} - {0}:
                part = self.tokens[i : i + size]
                matcher.set_seq1(part)
                score = matcher.ratio()
                if score > best[2] + 1e-9:
                    best = (i, i + len(part), score)
        return best


def _unknown(key: str, allowed: dict[str, str]) -> FcpCliError:
    near = suggest(key, allowed)
    return FcpCliError(f"Unknown key {key!r}", code="unknown_key", hint=(f"Did you mean {near[0]}? " if near else "") + f"Keys: {', '.join(allowed)}")


def _step(beat_step: Any) -> tuple[Op, dict[str, Any], Any, str | None]:
    """Split one ``do`` entry into operation, parameters, cue, and name."""
    if not isinstance(beat_step, dict) or "op" not in beat_step:
        raise FcpCliError('Every do entry needs "op"', hint='Example: {"op": "sfx.add", "sfx": "pop", "on": "monster"}')
    op = find_op(beat_step["op"])
    if op.name in MOVES_THE_VOICE:
        raise FcpCliError(
            f"{op.name} moves the voice, so later beats would slip",
            code="moves_the_voice",
            hint="Use the beat keys pause, chapter, or fast_talk, or run it after the story is built",
        )
    return op, {k: v for k, v in beat_step.items() if k not in ("op", "on", "as")}, beat_step.get("on"), beat_step.get("as")


def _show_step(show: Any) -> dict[str, Any]:
    if isinstance(show, str):
        return {"op": "clip.overlay", "media": show}
    if not isinstance(show, dict):
        raise FcpCliError("show must be a path, an object, or null")
    return {"op": "clip.overlay", **show}


def _text_step(text: Any) -> dict[str, Any]:
    return {"op": "title.add", **({"text": text} if isinstance(text, str) else text)}


def _slot(op: Op, params: dict[str, Any], *types: str) -> str | None:
    """Name of the first parameter of one of these types that was not given."""
    given = {k.replace("-", "_") for k in params}
    return next((a.name for a in op.args if a.type in types and not given & {a.name, *a.aliases}), None)


def _files_of(op: Op, params: dict[str, Any], folder: Path) -> tuple[dict[str, Any], list[str]]:
    """Make media paths absolute, relative to the storyboard's folder; list the missing ones."""
    out, missing = dict(params), []

    def fix(raw: Any) -> Any:
        if isinstance(raw, dict):
            return {**raw, "file": fix(raw["file"])} if "file" in raw else raw
        if not isinstance(raw, str):
            return raw
        p = Path(raw).expanduser()
        p = p if p.is_absolute() else folder / p
        if not p.is_file():
            p = named_media(raw) or p
        if not p.is_file():
            missing.append(raw)
        return str(p)

    for a in op.args:
        for key in (a.name, *a.aliases):
            if key in out and a.type == "file":
                out[key] = fix(out[key])
            elif key in out and a.type == "files" and isinstance(out[key], list):
                out[key] = [fix(v) for v in out[key]]
    return out, missing


def _segments(words: list[dict[str, Any]], first: int, last: int, pad: float, max_pause: float) -> list[tuple[float, float]]:
    """Speech in ``words[first:last]`` with long pauses cut out.

    Padding never reaches into the neighboring words, which belong to other beats.
    """
    before = words[first - 1]["end"] if first else 0.0
    after = words[last]["start"] if last < len(words) else float("inf")
    segs = [[max(before, words[first]["start"] - pad), words[first]["end"]]]
    for w in words[first + 1 : last]:
        if w["start"] - segs[-1][1] > max_pause + 2 * pad:
            segs[-1][1] += pad
            segs.append([w["start"] - pad, w["end"]])
        else:
            segs[-1][1] = max(segs[-1][1], w["end"])
    segs[-1][1] = min(after, segs[-1][1] + pad)
    return [(a, b) for a, b in segs]


def plan_story(
    story: dict[str, Any],
    *,
    folder: Path | None = None,
    check_files: bool = False,
    pad: float | None = None,
    max_pause: float | None = None,
    frame: RationalTime | None = None,
) -> dict[str, Any]:
    """Check a storyboard and work out when everything happens. Changes nothing.

    ``pad`` is the silence kept around speech; pauses longer than ``max_pause``
    are cut; both default to the profile's ``story`` section. Every mistake is
    reported at once.
    """
    taste = {**STORY_DEFAULTS, **profiles.active().section("story")}
    if wrong := sorted(set(taste) - set(STORY_DEFAULTS)):
        raise FcpCliError(f"Profile story section: unknown key {wrong[0]!r}", code="invalid_profile", hint=f"Allowed: {', '.join(STORY_DEFAULTS)}")
    pad = float(taste["pad"] if pad is None else pad)
    max_pause = float(taste["max_pause"] if max_pause is None else max_pause)
    folder = (folder or Path.cwd()).resolve()
    fd = frame or RationalTime.parse("1/60s")
    if not isinstance(story, dict) or not isinstance(story.get("beats"), list) or not story["beats"]:
        raise FcpCliError("A storyboard needs a list of beats", code="invalid_story", hint='Example: {"voice": "vo.wav", "words": "words.json", "beats": [{"say": "Making a game is hard", "show": "game.mov"}]}')
    problems: list[dict[str, Any]] = []
    notes: list[str] = []

    def problem(beat: int | None, exc: FcpCliError) -> None:
        problems.append({"beat": beat, **describe_error(exc)[0]})

    def locate(raw: Any, beat: int | None) -> str:
        p = Path(str(raw)).expanduser()
        p = p if p.is_absolute() else folder / p
        if not p.is_file():
            p = named_media(str(raw)) or p
        if check_files and not p.is_file():
            problem(beat, NotFoundError(f"File not found: {raw}", code="file_not_found", hint=f"Paths are relative to {folder}"))
        return str(p)

    for key in story:
        if key not in STORY_KEYS:
            problem(None, _unknown(key, STORY_KEYS))
    voice = locate(story["voice"], None) if story.get("voice") else None
    script = None
    if story.get("words"):
        source = story["words"]
        try:
            script = _Script(load_words(source if isinstance(source, list) else locate(source, None)))
        except FcpCliError as exc:
            problem(None, exc)

    beats: list[dict[str, Any]] = []
    clock = 0.0

    def snap(seconds: float) -> float:
        return RationalTime.from_seconds(seconds).snap_to_frame(fd).to_seconds()

    for i, raw in enumerate(story["beats"]):
        beat: dict[str, Any] = {"beat": i, "id": raw.get("id") if isinstance(raw, dict) else None, "words": [], "segments": [], "steps": []}
        beats.append(beat)
        if not isinstance(raw, dict):
            problem(i, FcpCliError("A beat must be an object"))
            continue
        for key in raw:
            if key not in BEAT_KEYS:
                problem(i, _unknown(key, BEAT_KEYS))
        ways = [w for w in ("say", "in", "pause") if raw.get(w) is not None]
        beat["say"] = raw.get("say", "")
        speed = float(raw.get("fast_talk") or 1.0)
        try:
            if len(ways) != 1:
                raise FcpCliError("A beat needs exactly one of say, in/out, or pause", code="invalid_beat")
            if ways[0] == "pause":
                beat["pause"] = snap(float(raw["pause"]))
            else:
                if voice is None:
                    raise FcpCliError("This beat speaks, but the story has no voice", code="missing_voice")
                if ways[0] == "say":
                    if script is None:
                        raise FcpCliError("say needs the story's words", code="missing_words", hint="Make them with: fcp-cli media transcribe <voice>. Or give in and out times.")
                    a, b, note = script.find(str(raw["say"]), raw.get("take"))
                    if note:
                        notes.append(f"beat {i}: {note}")
                    beat["segments"] = _segments(script.words, a, b, pad, max_pause)
                    spoken = script.words[a:b]
                else:
                    if raw.get("out") is None or float(raw["out"]) <= float(raw["in"]):
                        raise FcpCliError("A beat with in needs a later out", code="invalid_beat")
                    beat["segments"] = [(float(raw["in"]), float(raw["out"]))]
                    spoken = [w for w in (script.words if script else []) if float(raw["in"]) <= w["start"] < float(raw["out"])]
                beat["in"], beat["out"] = beat["segments"][0][0], beat["segments"][-1][1]
        except (FcpCliError, TypeError, ValueError) as exc:
            problem(i, exc if isinstance(exc, FcpCliError) else FcpCliError(f"Bad value in this beat: {exc}"))
            spoken = []

        beat["speed"] = speed
        card = 0.0
        if raw.get("chapter"):
            bound, _ = bind(find_op("title.chapter_card"), {"text": raw["chapter"], "at": 0})
            card = snap(RationalTime.parse(bound.get("duration", "1.8s"), frame_duration=fd).to_seconds())
            beat["chapter"] = {"text": raw["chapter"], **({"subtitle": raw["subtitle"]} if raw.get("subtitle") else {})}
        beat["card"] = card
        clock += card
        beat["at"] = round(clock, 4)
        cursor = clock
        for a, b in beat["segments"]:
            for w in spoken if beat["segments"] else []:
                if a - 0.001 <= w["start"] < b:
                    beat["words"].append({"word": w["word"], "start": cursor + (w["start"] - a) / speed, "end": cursor + (min(w["end"], b) - a) / speed})
            cursor += snap(snap(b - a) / speed)
        cursor += beat.get("pause", 0.0)
        beat["duration"] = round(cursor - clock, 4)
        clock = cursor

        # Everything that happens during the beat is checked now, before anything is built.
        steps: list[tuple[str, Any]] = []
        if "show" in raw:
            beat["shows"] = raw["show"] is not None
            if raw["show"] is not None:
                steps.append(("show", raw["show"]))
        if raw.get("text"):
            steps.append(("text", raw["text"]))
        listed = raw.get("do") or []
        steps += [("do", s) for s in (listed if isinstance(listed, list) else [listed])]
        named = {"show", "voice"}
        for role, spec in steps:
            try:
                entry = _show_step(spec) if role == "show" else _text_step(spec) if role == "text" else spec
                op, params, cue, name = _step(entry)
                params, missing = _files_of(op, params, folder)
                if check_files and missing:
                    raise NotFoundError(f"File not found: {missing[0]}", code="file_not_found", hint=f"Paths are relative to {folder}")
                unknown = sorted(find_refs(params) - named)
                if unknown:
                    raise FcpCliError(f"${unknown[0]} is not named in this beat", code="unknown_reference", hint=f"Available: {', '.join('$' + n for n in sorted(named))}")
                offset = _cue_offset(cue, beat)
                if op.name == "title.build" and "times" not in params:
                    offset, params = _follow_voice(params, beat, offset, cue is not None)
                trial = {k: PLACEHOLDER if find_refs({k: v}) else v for k, v in params.items()}
                for slot in (_slot(op, params, "timeline_time"), _slot(op, params, "target")):
                    if slot:
                        trial[slot] = PLACEHOLDER
                bind(op, trial)
                beat["steps"].append({"role": role, "op": op.name, "params": params, "offset": offset, "cued": cue is not None, "as": name})
                if name:
                    named.add(name)
            except FcpCliError as exc:
                problem(i, exc)

    ids = {str(b["id"]): b["beat"] for b in beats if b.get("id")}
    songs: list[dict[str, Any]] = []
    listed = story.get("music") or []
    for song in listed if isinstance(listed, list) else [listed]:
        song = {"file": song} if isinstance(song, str) else dict(song)
        for key in song:
            if key not in MUSIC_KEYS:
                problem(None, _unknown(key, MUSIC_KEYS))
        start = song.get("from_beat", 0)
        start = ids.get(str(start), start)
        if not isinstance(start, int) or not 0 <= start < len(beats):
            problem(None, FcpCliError(f"music from_beat {song.get('from_beat')!r} is not a beat", hint=f"Use 0 to {len(beats) - 1}, or a beat's id"))
            continue
        if "file" not in song:
            problem(None, FcpCliError("Every music entry needs file"))
            continue
        songs.append({**song, "file": locate(song["file"], None), "from_beat": start})
    songs.sort(key=lambda s: s["from_beat"])

    captions = story["captions"] if "captions" in story else taste["captions"] if script else None
    if captions:
        try:
            profiles.active().named("caption_styles", str(captions), "caption style")
            if script is None:
                raise FcpCliError("captions need the story's words", code="missing_words")
        except FcpCliError as exc:
            problem(None, exc)
    for i, beat in enumerate(beats):
        for step in beat["steps"]:
            left = _leaves(beats, i, clock) - beat["at"] - step["offset"]
            if step["role"] == "text" and step["op"] == "title.add" and "duration" not in step["params"] and left < 0.9:
                notes.append(f"beat {i}: {step['params'].get('text')!r} has only {max(0, left):.1f}s before the picture changes; put it on an earlier word, or give it a duration")
    if problems:
        first = problems[0]
        raise FcpCliError(
            f"The storyboard has {len(problems)} problem(s). First: {'story' if first['beat'] is None else 'beat ' + str(first['beat'])}: {first['message']}",
            code="invalid_story",
            hint=first.get("hint"),
            details={"problems": problems[:30]},
        )
    return {"duration": round(clock, 3), "voice": voice, "beats": beats, "music": songs, "captions": captions, "notes": notes}


def _leaves(beats: list[dict[str, Any]], i: int, total: float) -> float:
    """When the picture of beat ``i`` makes way for the next one or for a chapter card."""
    return next((n["at"] - n["card"] for n in beats[i + 1 :] if "shows" in n or n["card"]), total)


def _cue_offset(cue: Any, beat: dict[str, Any]) -> float:
    """Seconds into the beat for ``on``: a number, a spoken word, or ``word#2`` for its second use."""
    if cue is None:
        return 0.0
    if isinstance(cue, (int, float)) and not isinstance(cue, bool):
        return float(cue)
    text, _, nth = str(cue).partition("#")
    want = _tokens(text)
    spoken = [_token(w["word"]) for w in beat["words"]]
    hits = [i for i in range(len(spoken) - len(want) + 1) if want and spoken[i : i + len(want)] == want]
    index = int(nth or 1) - 1
    if index >= len(hits):
        raise FcpCliError(
            f"on: {cue!r} is not spoken in this beat",
            code="cue_not_found",
            hint=f"Words here: {' '.join(w['word'] for w in beat['words']) or '(none)'}. Or give seconds into the beat.",
        )
    return round(beat["words"][hits[index]]["start"] - beat["at"], 4)


def _piece_at(doc: FCPDocument, selector: str, t: float) -> ResolvedClip:
    """The clip itself, or the part of it on screen at ``t`` when a look has split it."""
    host = resolve_one(doc.sequence, selector, frame_duration=doc.frame_duration)

    def covers(c: ResolvedClip) -> bool:
        a = c.timeline_offset.to_seconds()
        return a - 1e-6 <= t < a + c.duration.to_seconds()

    if covers(host):
        return host
    same = (c for c in collect_clips(doc.sequence) if c.lane == host.lane and c.element.attrib.get("ref") == host.element.attrib.get("ref"))
    return next((c for c in same if covers(c)), host)


def _follow_voice(params: dict[str, Any], beat: dict[str, Any], offset: float, cued: bool) -> tuple[float, dict[str, Any]]:
    """Give each word of a build-up title the time it is spoken, when the voice says those words."""
    want = _tokens(str(params.get("text", "")))
    words = [w for w in beat["words"] if not cued or w["start"] - beat["at"] >= offset - 0.001]
    spoken = [_token(w["word"]) for w in words]
    hit = next((i for i in range(len(spoken) - len(want) + 1) if want and spoken[i : i + len(want)] == want), None)
    if hit is None or len(want) != len(str(params["text"]).split()):
        return offset, params
    first = words[hit]["start"]
    return round(first - beat["at"], 4), {**params, "times": [round(w["start"] - first, 3) for w in words[hit : hit + len(want)]]}


def build_story(
    doc: FCPDocument,
    story: dict[str, Any],
    *,
    folder: Path | None = None,
    check_files: bool = False,
    pad: float | None = None,
    max_pause: float | None = None,
) -> dict[str, Any]:
    """Build a storyboard at the end of the timeline. All of it is built, or nothing changes."""
    fd = doc.frame_duration
    plan = plan_story(story, folder=folder, check_files=check_files, pad=pad, max_pause=max_pause, frame=fd)
    beats, notes = plan["beats"], plan["notes"]
    work = doc.clone()
    base = work.recalculate_spine().to_seconds()

    # The voice goes down first, so every later step can connect to it.
    first_voice: str | None = None
    for b in beats:
        if b["card"]:
            insert_gap(work, b["card"], name="Chapter")
        for a, z in b["segments"]:
            res = add_clip(work, plan["voice"], in_time=a, out_time=z, audio_role="dialogue")
            b.setdefault("voice_id", res["id"])
            first_voice = first_voice or res["id"]
            if b["speed"] != 1:
                set_speed(work, f"id:{res['id']}", b["speed"], preserve_pitch=False)
        if b.get("pause"):
            insert_gap(work, b["pause"], name="Pause")
    total = work.recalculate_spine().to_seconds() - base

    def run(i: int, op_name: str, params: dict[str, Any]) -> Any:
        try:
            return call_op(work, op_name, params).value
        except Exception as exc:
            payload, code = describe_error(exc)
            raise FcpCliError(
                f"Beat {i}, {op_name}: {payload['message']}. Nothing was changed.",
                code=payload["code"], hint=payload.get("hint"), details={"beat": i, "op": op_name}, exit_code=code,
            ) from exc

    # Music comes before the beats, so a beat can cut it for a punchline.
    for n, song in enumerate(plan["music"]):
        start = beats[song["from_beat"]]["at"] - beats[song["from_beat"]]["card"]
        nxt = plan["music"][n + 1] if n + 1 < len(plan["music"]) else None
        end = beats[nxt["from_beat"]]["at"] - beats[nxt["from_beat"]]["card"] if nxt else total
        left = probe_media(song["file"]).duration.to_seconds() - float(song.get("in", 0))
        if left < end - start - 0.1:
            notes.append(f"music {Path(song['file']).name} ends {end - start - left:.1f}s before the next song; add another from_beat")
        extra = {k: song[k] for k in ("in", "volume_db", "loudness", "fade_in", "fade_out") if k in song}
        run(song["from_beat"], "audio.music_add", {"audio": song["file"], "at": base + start, "duration": min(left, end - start), **extra})

    show_id: str | None = None
    for i, b in enumerate(beats):
        begin = base + b["at"]
        if b.get("chapter"):
            run(i, "title.chapter_card", {**b["chapter"], "at": begin - b["card"], "duration": b["card"]})
        if "shows" in b:
            show_id = None
        ids = {"voice": b.get("voice_id") or first_voice or "", **({"show": show_id} if show_id else {})}
        for step in b["steps"]:
            op = find_op(step["op"])
            params, at = dict(step["params"]), begin + step["offset"]
            if step["role"] == "show":
                until = _leaves(beats, i, total)
                span = base + until - begin
                slot = _slot(op, params, "duration")
                if slot == "duration":
                    params["duration"] = span
            if (slot := _slot(op, params, "timeline_time")) == "at":
                params["at"] = at
            if "$show" in json.dumps(params, default=str) and not show_id:
                raise FcpCliError(f"Beat {i}: nothing is shown here, so $show has no clip", code="unknown_reference", hint="Add show to this beat or an earlier one")
            if (slot := _slot(op, params, "target")) and any(a.name == slot and a.required for a in op.args):
                params[slot] = "$show" if show_id else "$voice"
            params = fill_refs(work, params, ids)
            clip_at = next((a.name for a in op.args if a.type == "clip_time" and a.name == "at"), None)
            if clip_at and "at" not in params and params.get("target"):
                # The moment is a timeline time; this operation wants time inside its clip.
                host = _piece_at(work, str(params["target"]), at)
                begun = host.timeline_offset.to_seconds()
                if step["cued"] or begun < begin - fd.to_seconds() / 2:
                    params["target"] = f"id:{host.clip_id}"
                    params["at"] = max(0.0, at - begun)
            if step["role"] == "text" and op.name == "title.add" and "duration" not in params:
                # A remark belongs to the picture it is about, but must stay readable.
                leaves = base + _leaves(beats, i, total)
                normal = max(1.2, min(6.0, 0.8 + len(str(params.get("text", "")).split()) * 0.33))
                params["duration"] = max(0.7, min(normal, leaves - at))
            made = run(i, step["op"], params)
            if step["role"] == "show":
                show_id = primary_id(made)
                if show_id:
                    ids["show"] = show_id
                    got = resolve_one(work.sequence, f"id:{show_id}", frame_duration=fd).duration.to_seconds()
                    if got < span - 0.1:
                        notes.append(f"beat {i}: the picture lasts {got:.1f}s but must cover {span:.1f}s; show something new in between")
            if step["as"]:
                ids[step["as"]] = primary_id(made) or ""

    if plan["voice"] and profiles.active().defaults_for("audio.voice"):
        run(0, "audio.voice", {"target": "all"})
    if plan["captions"]:
        said = [w for b in beats for w in b["words"]]
        run(0, "title.kinetic_captions", {"source": [{**w, "start": w["start"] + base, "end": w["end"] + base} for w in said], "style": plan["captions"]})
    doc.adopt(work)
    return {"duration": round(total, 3), "starts_at": round(base, 3), "beats": len(beats), "notes": notes}

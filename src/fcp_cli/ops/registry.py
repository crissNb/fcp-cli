"""One definition per editing operation.

The command line, batch plans, ``schema`` output, and profile defaults are all
built from ``OPS``, so they cannot drift apart. Types, defaults, and which
parameters are required come from the function signatures.

Every argument has one public name, used as ``--name`` on the command line and as
``"name"`` in a batch step. The Python parameter name is accepted as an alias.
"""

from __future__ import annotations

from dataclasses import dataclass, field
import inspect
import json
import re
from typing import Any, Callable

from fcp_cli import profiles
from fcp_cli.catalog.builtins import TRANSITION_ALIASES
from fcp_cli.core.document import FCPDocument
from fcp_cli.core.errors import FcpCliError, NotFoundError, suggest
from fcp_cli.ops import (
    audio_ops,
    effects_ops,
    gag_ops,
    look_ops,
    marker_ops,
    montage_ops,
    motion_ops,
    speed_ops,
    timeline_ops,
    title_ops,
    viral_ops,
)

# ----------------------------------------------------------------------
# Argument types
# ----------------------------------------------------------------------
TYPE_ABOUT = {
    "timeline_time": "seconds on the timeline: 3.5, \"3.5s\", \"01:23.5\", or \"45f\" for frames",
    "clip_time": "seconds from the start of the clip: 1.5, \"1.5s\", or \"45f\" for frames",
    "source_time": "seconds inside the media file: 1.5, \"1.5s\", or \"01:23.5\"",
    "duration": "length in seconds: 2, \"2s\", or \"45f\" for frames",
    "target": "clip selector: id:c_003, @0 (first main clip), last, all, lane:1, lane:1@0, at:12.5, name:intro, range:0..3",
    "point": "X,Y in canvas pixels from the center (+x right, +y up); [x, y] in a plan",
    "focus": "X,Y from 0 to 1, measured from the top left; [x, y] in a plan",
    "scale": "size multiplier, or X,Y for uneven scaling",
    "rect": "L,T,R,B in percent of the clip cut from each side; [l, t, r, b] in a plan",
    "region": "part of the picture to show: left,top,right,bottom from 0 to 1, measured from the top left; [l, t, r, b] in a plan",
    "color": "a name (white, red), #rrggbb, or \"r g b a\" from 0 to 1",
    "file": "path to a media file",
    "files": "paths to media files",
    "words_file": "path to a .json or .srt file",
    "numbers": "comma-separated numbers; a list in a plan",
    "ints": "comma-separated whole numbers; a list in a plan",
    "times": "one or more times; a list in a plan",
    "words": "comma-separated words; a list in a plan",
    "map": "KEY=VALUE, repeatable; an object in a plan",
    "json": "JSON; a plain list in a plan",
}

_BY_ANNOTATION = {
    "str": "text", "str | Path": "file", "int": "int", "float": "number", "bool": "bool",
    "TimeLike": "duration", "tuple[float, float]": "point", "float | tuple[float, float]": "scale",
    "tuple[float, float, float, float]": "rect", "list[float]": "numbers", "list[int]": "ints", "list[TimeLike]": "times",
    "list[str]": "words", "list[str | Path]": "files", "dict[str, Any]": "map", "dict[str, str]": "map",
    "str | int": "text",
}


@dataclass(frozen=True)
class Arg:
    """One argument of an operation."""

    param: str
    name: str
    type: str
    about: str
    default: Any = None
    required: bool = False
    positional: bool = False
    choices: tuple[str, ...] = ()
    negative: str | None = None  # flag that means "false", without dashes
    can_be_none: bool = False  # "none" switches the feature off

    @property
    def aliases(self) -> tuple[str, ...]:
        """Other accepted names, not counting the inverted one."""
        return (self.param,) if self.param != self.name else ()

    @property
    def flag(self) -> str:
        return "--" + self.name.replace("_", "-")


@dataclass(frozen=True)
class Op:
    name: str
    fn: Callable[..., Any]
    about: str
    args: tuple[Arg, ...]
    hidden: tuple[str, ...] = ()
    example: dict[str, Any] = field(default_factory=dict)
    either: tuple[str, ...] = ()  # alternatives: giving one ignores the profile's value for the others

    @property
    def cli(self) -> tuple[str, ...]:
        return tuple(part.replace("_", "-") for part in self.name.split("."))

    @property
    def group(self) -> str:
        return self.name.split(".")[0]


OPS: dict[str, Op] = {}
ALIASES: dict[str, str] = {}


@dataclass(frozen=True)
class A:
    """Overrides for one parameter; anything left out comes from the signature."""

    name: str | None = None
    type: str | None = None
    about: str | None = None
    choices: tuple[str, ...] = ()
    negative: str | None = None


# Shared meanings, so every operation names and describes the same thing the same way.
COMMON: dict[str, A] = {
    "selector": A("target", "target", "clip to change"),
    "target_selector": A("target", "target", "clip to change"),
    "media_path": A("media", "file", "media file"),
    "at_time": A("at", "timeline_time", "timeline time"),
    "at_rel": A("at", "clip_time", "start inside the clip"),
    "at_rel_time": A("at", "clip_time", "start inside the clip"),
    "start_rel": A("at", "clip_time", "start inside the clip"),
    "in_time": A("in", "source_time", "where to start in the media file"),
    "out_time": A("out", "source_time", "where to stop in the media file"),
    "duration": A(None, "duration", "how long"),
    "lane": A(about="layer: positive above the main storyline, negative below; the nearest free one is used when omitted"),
    "position": A(type="point", about="where on screen"),
    "scale": A(about="size multiplier"),
    "rotation": A(about="degrees, counterclockwise"),
    "opacity": A(about="0 to 1"),
    "blend_mode": A(about="how it mixes with the layers below, such as screen or multiply"),
    "conform": A(about="how media fits the frame", choices=("fit", "fill", "none")),
    "name": A(about="label shown in Final Cut Pro"),
    "volume_db": A(about="level in dB"),
    "audio_role": A(about="audio role, such as dialogue, music, or effects"),
    "video_role": A(about="video role"),
    "sfx_query": A("sfx", "text", "sound cue, catalog search, or file; none for silence"),
    "sfx_volume_db": A("sfx_db", None, "sound level in dB; the profile's cue level when omitted"),
    "params": A("param", "map", "published template parameter"),
    "text": A(about="text to show"),
    "style": A(about="named text style from the active profile (see: profile show)"),
    "look": A(about="named look from the active profile (see: profile show)"),
    "focus": A(type="focus", about="point to move toward"),
    "color": A(type="color", about="color"),
    "music_path": A("music", "file", "music file"),
    "fade_in": A(type="duration", about="fade-in length"),
    "fade_out": A(type="duration", about="fade-out length"),
    "preserve_pitch": A(about="keep the original pitch"),
    "quality": A(about="how in-between frames are made", choices=("floor", "nearest-neighbor", "frame-blending", "optical-flow-classic", "optical-flow", "optical-flow-frc")),
    "note": A(about="longer note text"),
    "background": A(type="color", about="background color"),
    "seed": A(about="change this for a different random result"),
    "motion": A(about="entrance"),
    "region": A(type="region", about="show only this part, enlarged to fill the frame; for screen recordings"),
}


def op(
    name: str,
    fn: Callable[..., Any],
    about: str | None = None,
    *,
    pos: tuple[str, ...] = (),
    hidden: tuple[str, ...] = (),
    aliases: tuple[str, ...] = (),
    example: dict[str, Any] | None = None,
    either: tuple[str, ...] = (),
    **over: A,
) -> None:
    """Register an operation. ``pos`` lists command-line positionals by parameter name."""
    doc = " ".join((about or (inspect.getdoc(fn) or "").split("\n\n")[0]).split())
    args: list[Arg] = []
    for param in list(inspect.signature(fn).parameters.values())[1:]:
        if param.name in hidden:
            continue
        common, own = COMMON.get(param.name, A()), over.get(param.name, A())
        ann = str(param.annotation).replace(" | None", "")
        required = param.default is inspect.Parameter.empty
        args.append(
            Arg(
                param=param.name,
                name=own.name or common.name or param.name,
                type=own.type or common.type or _BY_ANNOTATION.get(ann, "json"),
                about=own.about or common.about or "",
                default=None if required else param.default,
                required=required,
                positional=param.name in pos,
                choices=own.choices or common.choices,
                negative=own.negative,
                can_be_none="None" in str(param.annotation),
            )
        )
    args.sort(key=lambda a: pos.index(a.param) if a.positional else len(pos))
    OPS[name] = Op(name, fn, doc, tuple(args), hidden, example or {}, either)
    for alias in aliases:
        ALIASES[alias] = name


# ----------------------------------------------------------------------
# Wrappers for commands that are one side of a more general function
# ----------------------------------------------------------------------
def _jcut(doc: FCPDocument, target_selector: str, lead: Any) -> dict[str, Any]:
    """J-cut: this clip's sound starts before its picture."""
    return timeline_ops.set_split_edit(doc, target_selector, jcut_lead=lead)


def _lcut(doc: FCPDocument, target_selector: str, trail: Any) -> dict[str, Any]:
    """L-cut: this clip's sound continues under the next picture."""
    return timeline_ops.set_split_edit(doc, target_selector, lcut_trail=trail)


def _zoom_out(doc: FCPDocument, selector: str, start_scale: float = 1.18, end_scale: float = 1.0) -> dict[str, Any]:
    """Slow zoom out over the whole clip."""
    return motion_ops.apply_zoom(doc, selector, start_scale=start_scale, end_scale=end_scale)


# ----------------------------------------------------------------------
# Clips
# ----------------------------------------------------------------------
op("clip.add", timeline_ops.add_clip, "Add media to the main storyline (at the end unless told otherwise).",
   pos=("media_path",), hidden=("default_still_duration",),
   at_index=A(about="position in the main storyline, 0 is first"),
   at_time=A(about="insert at the cut nearest this timeline time"),
   example={"media": "talk.mov", "in": 2, "duration": 8})
op("clip.overlay", timeline_ops.overlay_clip, "Connect a video, image, or sound above or below the main storyline.",
   pos=("media_path",), hidden=("default_still_duration",),
   target_selector=A(about="attach to this clip instead of the one under the start time"),
   mute_audio=A(about="turn the media's own sound all the way down", negative="keep-audio"),
   example={"media": "broll.mov", "at": 3, "duration": 2, "scale": 0.8})
op("clip.card", look_ops.add_card, pos=("media_path",),
   motion=A(about="entrance", choices=look_ops.ENTRANCES),
   drift=A(about="grow very slowly while on screen"),
   example={"media": "code.png", "at": 12, "duration": 2.5, "background": "white"})
op("clip.pane", look_ops.add_pane, pos=("media_path",),
   behind=A(type="file", about="footage to blur behind the pane; the shot on screen when omitted"),
   behind_in=A(type="source_time", about="where that footage starts"),
   color=A(about="color of the pane"), scale=A(about="size of the picture, 1 fits it inside the frame"),
   padding=A(about="edge around the picture as a share of the frame height"),
   dim=A(about="brightness of the blurred footage, 0 to 1"), blur=A(about="strength of the blur, 0 to 100"),
   motion=A(about="entrance", choices=look_ops.ENTRANCES),
   example={"media": "notes.png", "at": 2, "duration": 4, "behind": "gameplay.mov", "behind_in": 30})
op("clip.compare", look_ops.compare, pos=("media",),
   media=A(type="files", about="2 to 4 clips or images; in a plan each may be {file, in, region}"),
   labels=A(type="words", about="one label per clip"), height=A(about="height of the clips as a share of the frame"),
   gap=A(about="space between clips as a share of the frame width"), style=A(about="named text style of the labels"),
   example={"media": ["force.mov", "velocity.mov"], "at": 12, "duration": 4, "labels": ["Force", "VelocityChange"]})
op("clip.storyline", timeline_ops.add_storyline, pos=("media",),
   media=A(type="files", about="shots in order; in a plan each may be {file, in, duration, scale, position, region}"),
   clip_duration=A(about="length of each shot"),
   transition=A(about="transition between shots; none for plain cuts"),
   transition_duration=A(about="length of each transition"),
   transition_in=A(about="also transition into the first shot"),
   transition_out=A(about="also transition out of the last shot"),
   example={"media": ["a.png", "b.png", "c.png"], "at": 4, "clip_duration": 1.5, "transition": "slide"})
op("clip.blade", timeline_ops.blade_clip, pos=("target_selector", "cut_times"),
   cut_times=A("cuts", "times", "where to cut, in seconds from the start of the clip"),
   timeline_mode=A("timeline", about="read the cuts as timeline times"),
   example={"target": "@0", "cuts": [2.5, 6]})
op("clip.trim", timeline_ops.trim_clip, "Shorten or re-time a clip's edges.", pos=("target_selector",),
   trim_start=A(type="duration", about="remove this much from the start"),
   trim_end=A(type="duration", about="remove this much from the end"),
   new_in=A("in", "source_time", "new start in the media file"),
   new_out=A("out", "source_time", "new end in the media file"),
   new_duration=A("duration", "duration", "new length"),
   example={"target": "@0", "trim_end": 1.5})
op("clip.remove", timeline_ops.remove_clip, "Remove clips and close the hole.", pos=("target_selector",),
   ripple=A(about="close the hole", negative="gap"), example={"target": "id:c_004"})
op("clip.reorder", timeline_ops.reorder_clip, "Move a main-storyline clip to another place.",
   pos=("target_selector", "new_index"), new_index=A(about="new position, 0 is first"),
   example={"target": "@3", "new_index": 0})
op("clip.duplicate", timeline_ops.duplicate_clip, "Copy a clip next to itself.", pos=("target_selector",),
   after=A(about="put the copy after the original", negative="before"), example={"target": "@0"})
op("clip.enable", timeline_ops.set_clip_enabled, "Turn clips on or off without removing them.", pos=("target_selector",),
   enabled=A(about="show and hear the clip", negative="off"), example={"target": "lane:2", "enabled": False})
op("clip.gap", timeline_ops.insert_gap, "Insert empty time between main-storyline clips.", pos=("duration",),
   at_index=A(about="position in the main storyline, 0 is first"), example={"duration": 1})
op("clip.open_time", timeline_ops.open_time, pos=("at_time", "duration"), example={"at": 14.2, "duration": 1.5})
op("clip.close_holes", timeline_ops.close_holes, longest=A(type="duration", about="leave longer black moments alone"), example={})
op("clip.jcut", _jcut, pos=("target_selector", "lead"), lead=A(type="duration", about="how early the sound starts"),
   example={"target": "@1", "lead": 0.4})
op("clip.lcut", _lcut, pos=("target_selector", "trail"), trail=A(type="duration", about="how long the sound continues"),
   example={"target": "@1", "trail": 0.4})
op("clip.split_edit", timeline_ops.set_split_edit, "Set both sides of a J/L cut at once.", pos=("target_selector",),
   jcut_lead=A(type="duration", about="how early the sound starts"),
   lcut_trail=A(type="duration", about="how long the sound continues"),
   example={"target": "@1", "jcut_lead": 0.4})
op("clip.compound", timeline_ops.create_compound_clip, "Wrap neighboring main-storyline clips into one compound clip.",
   pos=("start_index", "end_index"), start_index=A(about="first clip, 0 is first"), end_index=A(about="last clip, included"),
   example={"start_index": 0, "end_index": 2, "name": "Intro"})

# ----------------------------------------------------------------------
# Speed
# ----------------------------------------------------------------------
op("speed.set", speed_ops.set_speed, "Play clips faster or slower.", pos=("target_selector", "rate"),
   rate=A(about="2 is twice as fast, 0.5 is half speed"), example={"target": "@2", "rate": 2})
op("speed.ramp", speed_ops.add_speed_ramp, "Change speed smoothly through a clip.", pos=("target_selector",),
   segments=A(about='list of {"src_duration": seconds of source, "rate": speed}'),
   transition_sec=A(about="seconds taken to change between speeds"),
   example={"target": "@0", "segments": [{"src_duration": 2, "rate": 1}, {"src_duration": 4, "rate": 6}, {"src_duration": 2, "rate": 1}]})
op("speed.velocity", speed_ops.set_velocity, pos=("target_selector",),
   fast=A(about="speed of the rush"), slow=A(about="speed of the glide"),
   slow_at=A(about="where in each pulse the glide begins, 0 to 1"), pulses=A(about="how many times to repeat"),
   example={"target": "@1", "fast": 2.5, "slow": 0.35})
op("speed.freeze", speed_ops.freeze_frame, "Hold one frame, then continue.", pos=("target_selector",),
   hold_duration=A("hold", "duration", "how long to hold"), example={"target": "@0", "at": 3, "hold": 1.5})
op("speed.reverse", speed_ops.reverse_clip, "Play a clip backwards.", pos=("target_selector",),
   rate=A(about="2 is twice as fast"), example={"target": "@0"})

# ----------------------------------------------------------------------
# Motion
# ----------------------------------------------------------------------
op("motion.transform", motion_ops.set_transform, "Set position, size, rotation, opacity, or crop.", pos=("selector",),
   anchor=A(type="point", about="pivot point"),
   crop_mode=A(about="trim cuts the edges off; crop also fills the frame", choices=("trim", "crop")),
   crop_rect=A(about="how much to cut from each side"),
   region=A(about="show only this part, enlarged to fill the frame, such as a recording without its menu and title bars"),
   example={"target": "lane:1@0", "position": [480, 0], "scale": 0.5})
op("motion.keyframe", motion_ops.add_keyframes, "Animate one property by hand.", pos=("selector", "target_attr"),
   aliases=("motion.keyframes",),
   target_attr=A("attr", about="property to animate", choices=("position", "scale", "rotation", "anchor", "opacity")),
   points=A(about='list of [clip time, value], such as [[0, 1], [0.5, 1.4]] for scale or [[0, [0, 0]], [1, [200, 50]]] for position'),
   interp=A(about="easing", choices=("linear", "ease", "easeIn", "easeOut")),
   curve=A(about="path between points", choices=("linear", "smooth")),
   replace=A(about="replace existing keyframes of this property"),
   example={"target": "@0", "attr": "scale", "points": [[0, "1 1"], [0.5, "1.4 1.4"]]})
op("motion.zoom_in", motion_ops.apply_zoom, "Slow zoom in over the whole clip.", pos=("selector",), aliases=("motion.zoom",),
   start_scale=A("from", about="starting size"), end_scale=A("to", about="ending size"),
   start_pos=A(type="point", about="starting position"), end_pos=A(type="point", about="ending position"),
   interp=A(about="easing", choices=("linear", "ease", "easeIn", "easeOut")),
   example={"target": "@0", "to": 1.15})
op("motion.zoom_out", _zoom_out, pos=("selector",),
   start_scale=A("from", about="starting size"), end_scale=A("to", about="ending size"), example={"target": "@0"})
op("motion.zoom_to", motion_ops.apply_zoom_to, "Zoom to a spot in the picture, hold, and optionally return.", pos=("selector",),
   scale=A(type="number", about="how far to zoom"), zoom_dur=A(about="seconds to get there"),
   hold=A(about="seconds to stay before returning; stays zoomed when omitted"),
   out_dur=A(about="seconds to return"),
   example={"target": "lane:1@0", "focus": [0.72, 0.31], "scale": 3, "at": 0.6})
op("motion.zoom_punch", motion_ops.apply_zoom_punch, "Fast zoom with a bounce, for emphasis.", pos=("selector",),
   base_scale=A(about="size before the punch"), peak_scale=A("peak", about="largest size, as a multiple of the clip's own size"),
   settle_scale=A("settle", about="size it lands on, as a multiple of the clip's own size"), punch_dur=A("dur", about="seconds the punch takes"),
   overshoot=A(about="bounce past the final size"), hold=A(about="seconds before returning to the old size"),
   example={"target": "@0", "at": 2.4})
op("motion.ken_burns", motion_ops.apply_ken_burns, "Pan and zoom across the whole clip.", pos=("selector",),
   start_rect=A(about="starting frame"), end_rect=A(about="ending frame"),
   focal_x=A(about="point to frame, 0 left to 1 right"), focal_y=A(about="point to frame, 0 top to 1 bottom"),
   zoom_factor=A("zoom", about="how much closer"), direction=A(about="direction", choices=("in", "out")),
   example={"target": "lane:1@0", "zoom": 1.2})
op("motion.shake", motion_ops.apply_shake, "Camera shake.", pos=("selector",),
   style=A(about="kind of shake", choices=("subtle", "handheld", "impact", "earthquake", "rage")),
   intensity=A(about="strength, 1 is normal"), duration=A(type="number", about="seconds"),
   frequency=A(about="shakes per second"), decay=A(about="fade the shake out"),
   example={"target": "@0", "at": 2.4, "style": "impact"})
op("motion.pop_in", motion_ops.apply_pop_in, "Bounce into view.", pos=("selector",),
   duration=A(type="number", about="seconds"), overshoot_scale=A("overshoot", about="how far past the final size"),
   final_scale=A(about="ending size"), start_scale=A(about="starting size"), example={"target": "lane:1@0"})
op("motion.slide", motion_ops.apply_slide, "Slide in from, or out to, a screen edge.", pos=("selector",),
   direction=A(about="edge", choices=("left", "right", "top", "bottom", "up", "down")),
   mode=A(about="enter or leave", choices=("in", "out")), duration=A(type="number", about="seconds"),
   overshoot=A(about="slide slightly past and back"), example={"target": "lane:1@0", "direction": "right"})
op("motion.whip_pan", motion_ops.apply_whip_pan, "Very fast slide with motion blur.", pos=("selector",),
   direction=A(about="edge", choices=("left", "right", "up", "down")), duration=A(type="number", about="seconds"),
   add_blur=A("blur", about="add motion blur"), example={"target": "@1"})
op("motion.drift", motion_ops.apply_drift, "Slow continuous movement so stills never look frozen.", pos=("selector",),
   scale_delta=A(about="how much it grows"), dx=A(about="pixels to the right"), dy=A(about="pixels up"),
   example={"target": "lane:1@0"})
op("motion.pip", motion_ops.apply_pip, "Picture-in-picture and split-screen layouts.", pos=("selector",),
   layout=A(about="arrangement", choices=tuple(motion_ops.LAYOUTS)), margin=A(about="pixels from the edge"),
   scale=A(type="number"), example={"target": "lane:1@0", "layout": "top-right"})
op("motion.beat_pulse", montage_ops.beat_pulse, pos=("selector",),
   times=A(about="timeline seconds of the beats, instead of a music file"),
   music_offset=A(about="timeline second where the song's own time zero falls"),
   scale=A(type="number", about="size on the beat"), every=A(about="use every Nth beat"), max_pulses=A(about="upper limit"),
   example={"target": "@0", "times": [1.0, 1.5, 2.0]})

# ----------------------------------------------------------------------
# Titles
# ----------------------------------------------------------------------
_TEXT_LOOK = {
    "template": A(about="title template name or alias"),
    "font": A(about="font family"), "font_size": A(about="points, for a 1080-line frame"), "font_face": A(about="Bold, Italic, Regular"),
    "stroke_color": A(type="color", about="outline color"), "stroke_width": A(about="outline width; negative keeps the letters filled"),
    "shadow_color": A(type="color", about="shadow color"), "shadow_offset": A(about='"distance angle"'), "shadow_blur": A(about="softness"),
    "alignment": A(about="text alignment", choices=("left", "center", "right", "justified")),
}
op("title.add", title_ops.add_title, "Put text on screen in a named style.", pos=("text",),
   duration=A(about="how long; long enough to read when omitted"),
   scale=A(type="number"), animation=A(about="entrance", choices=title_ops.ANIMATIONS),
   target_selector=A(about="attach to this clip instead of the one under the start time"), **_TEXT_LOOK,
   example={"text": "wait, what?", "at": 4.2, "style": "caption"})
op("title.chapter_card", gag_ops.chapter_card, pos=("text",),
   subtitle=A(about="smaller second line"), subtitle_style=A(about="text style for the second line"),
   insert=A(about="push the video later to make room"), marker=A(about="add a chapter marker"),
   example={"text": "Chapter 2", "subtitle": "The monster", "at": 95})
op("title.counter", gag_ops.counter, pos=("to_value",),
   to_value=A("to", about="number to land on"), from_value=A("from", about="number to start from"),
   duration=A(about="how long it races"), hold=A(type="duration", about="how long the final number stays"),
   label=A(about="text above the number"), prefix=A(about="text before the number, such as $"),
   suffix=A(about="text after the number"), decimals=A(about="digits after the point"),
   acceleration=A(about="1 is steady; higher starts slow and explodes"),
   tick_sfx=A(about="sound while counting; none for silence"), end_sfx=A(about="sound when it lands; none for silence"),
   example={"to": 1000000, "at": 8, "prefix": "$", "label": "server bill"})
op("title.kinetic_captions", title_ops.add_kinetic_captions, "Animated captions timed to the spoken words.", pos=("source",),
   source=A(type="words_file", about="word-level .json (best) or .srt; in a plan also a list of {word, start, end}"),
   style=A(about="named caption style from the active profile"),
   words_per_group=A("words", about="words on screen at once"), highlight=A(about="color the spoken word"),
   highlight_color=A(type="color", about="color of the spoken word"), base_color=A(type="color", about="color of the other words"),
   font=A(about="font family"), font_size=A(about="points, for a 1080-line frame"),
   y_position=A("y", about="canvas pixels from the center, negative is lower"),
   pop_animation=A("pop", about="pop each group in"), uppercase=A(about="capitals", negative="keep-case"),
   start_offset=A(type="number", about="add this many seconds to every word"),
   from_time=A("from", "number", "only words after this timeline second"), to_time=A("to", "number", "only words before this timeline second"),
   example={"source": "words.json", "style": "viral-bold"})
op("title.build", title_ops.build_up_title, "Text that grows word by word as it is spoken.", pos=("text",),
   text=A(about="all the words"), times=A(type="numbers", about="seconds after at for each word; filled in by a storyboard"),
   every=A(about="seconds between words when times is not given"), hold=A(about="how long the full text stays"),
   style=A(about="named text style from the active profile"), position=A(about="canvas pixels from the center"), lane=A(about="layer; a free one when omitted"),
   example={"text": "Let's talk about sounds", "at": 4, "every": 0.25})
op("title.import_srt", title_ops.import_srt_native_captions, "Import an SRT file as closed captions.", pos=("srt_path",),
   srt_path=A("srt", "file", "caption file"), role=A(about="caption role"), lane=A(about="layer"), example={"srt": "captions.srt"})

# ----------------------------------------------------------------------
# Effects, looks, transitions, generators
# ----------------------------------------------------------------------
op("fx.video.add", effects_ops.add_video_effect, "Add a video effect.", pos=("selector", "effect_query"),
   effect_query=A("effect", about="effect name (see: catalog list --type video)"),
   keyframed_params=A(about="object of parameter name to [[clip time, value], ...]"),
   enabled=A(about="effect is on"), name_override=A(about="label shown in Final Cut Pro"),
   example={"target": "@0", "effect": "gaussian-blur"})
op("fx.video.masked", effects_ops.add_masked_video_effect, "Add a video effect inside a shape mask.", pos=("selector", "effect_query"),
   effect_query=A("effect", about="effect name"), mask_name=A(about="kind of mask"), mask_params=A(about="mask parameters"),
   effect_params=A("param", about="effect parameters"), inverted=A(about="affect outside the mask instead"),
   example={"target": "@0", "effect": "gaussian-blur", "inverted": True})
op("fx.video.remove", effects_ops.remove_video_effect, "Remove a video effect.", pos=("selector", "effect_name"),
   effect_name=A("effect", about="effect name"), example={"target": "@0", "effect": "Gaussian Blur"})
op("fx.video.toggle", effects_ops.toggle_video_effect, "Turn a video effect on or off.", pos=("selector", "effect_name"),
   effect_name=A("effect", about="effect name"), enabled=A(about="effect is on", negative="off"),
   example={"target": "@0", "effect": "Gaussian Blur", "enabled": False})
op("fx.audio.add", audio_ops.add_audio_effect, "Add an audio effect or preset.", pos=("selector", "effect_or_bundle"),
   aliases=("audio.fx.add",), effect_or_bundle=A("effect", about="effect or preset, such as limiter or telephone"),
   enabled=A(about="effect is on"), example={"target": "@0", "effect": "telephone"})
op("fx.audio.remove", audio_ops.remove_audio_effect, "Remove an audio effect.", pos=("selector", "effect_name"),
   aliases=("audio.fx.remove",), effect_name=A("effect", about="effect name"), example={"target": "@0", "effect": "Limiter"})
op("look.apply", look_ops.apply_look, pos=("selector", "look"),
   duration=A(about="how much of the clip to change; all of it when omitted"), sfx=A(about="play the look's sound"),
   example={"target": "lane:1@0", "look": "flashback"})
op("look.blur_background", look_ops.blur_background, pos=("selector",),
   zoom=A(about="size of the blurred copy"), dim=A(about="brightness of the blurred copy, 0 to 1"),
   example={"target": "@0"})
op("transition.add", effects_ops.add_transition, "Add a transition after a main-storyline clip.",
   pos=("after_clip_index", "transition_query"),
   after_clip_index=A("after", about="the clip before the cut: its position (0 is first) or a selector"),
   transition_query=A("transition", about=f"transition name, such as {', '.join(list(TRANSITION_ALIASES)[:6])}"),
   example={"after": 0, "transition": "cross-dissolve"})
op("transition.remove", effects_ops.remove_transition, "Remove the transition after a main-storyline clip.", pos=("after_clip_index",),
   after_clip_index=A("after", about="the clip before the cut: its position (0 is first) or a selector"), example={"after": 0})
op("generator.add", effects_ops.add_generator, "Add a Final Cut Pro generator.", pos=("generator_query",),
   generator_query=A("generator", about="generator name (see: catalog list --type generator)"),
   lane=A(about="layer; 0 inserts it into the main storyline"), example={"generator": "whites", "at": 3, "duration": 2, "lane": 1})
op("generator.solid", effects_ops.add_solid, pos=("color",), example={"color": "black", "at": 3, "duration": 2})
op("generator.flash", effects_ops.add_flash_frame, pos=(),
   duration_frames=A("frames", about="length in frames"), peak_opacity=A(about="strength, 0 to 1"), example={"at": 2.4})

# ----------------------------------------------------------------------
# Sound
# ----------------------------------------------------------------------
op("audio.volume", audio_ops.set_volume, "Set level and fades.", pos=("selector",), hidden=("fade_in_type", "fade_out_type"),
   db=A(about="level in dB"), keyframes=A(about="list of [clip time, dB]"), example={"target": "@0", "db": 3})
op("audio.duck", audio_ops.duck_audio, "Lower music while someone speaks.", pos=("music_selector",),
   music_selector=A("music_target", "target", "music clip"), dialogue_selector=A("dialogue", "target", "clips that count as speech"),
   intervals=A(about="speech as [[start, end], ...] in timeline seconds"),
   base_db=A(about="music level without speech"), duck_db=A(about="music level under speech"),
   attack=A(about="seconds to go down"), release=A(about="seconds to come back"),
   example={"music_target": "lane:-10@0", "dialogue": "all"})
op("audio.voice", audio_ops.voice_chain, "Give every voice clip the same level and effects.", pos=("selector",),
   db=A(about="voice level in dB"), effects=A(about="audio effects, in order"),
   example={"target": "all", "db": 4, "effects": ["limiter"]})
op("audio.role", audio_ops.set_role, "Say whether a sound is dialogue, music, or an effect.", pos=("selector", "role"),
   role=A(about="dialogue, music, effects, or a role of your own; a subrole follows a dot"),
   example={"target": "@0", "role": "dialogue"})
op("audio.drop", audio_ops.drop_music, pos=(), floor_db=A(about="level during the silence"),
   fade=A(about="seconds of fade on each side"), example={"at": 21.4, "duration": 1.2, "sfx": "record-scratch"})
op("audio.enhance", audio_ops.enhance_audio, "Voice isolation, loudness, noise removal, and EQ.", pos=("selector",),
   voice_isolation=A(about="0 to 100"), loudness_amount=A("loudness", about="0 to 100"), loudness_uniformity=A("uniformity", about="0 to 100"),
   noise_reduction=A(about="0 to 100"), hum_frequency=A("hum_hz", about="50 or 60"), eq_mode=A("eq", about="equalizer preset, such as voice_enhance"),
   example={"target": "@0", "voice_isolation": 50})
op("audio.pan", audio_ops.set_pan, "Move sound left or right.", pos=("selector", "amount"),
   amount=A(about="-100 left to 100 right"), mode=A(about="pan mode"), example={"target": "@0", "amount": -40})
op("audio.mute", audio_ops.mute_audio_range, "Silence part of a clip.", pos=("selector",), hidden=("fade_in", "fade_out"),
   example={"target": "@0", "at": 2, "duration": 0.5})
op("audio.music_add", audio_ops.add_music, "Add background music.", pos=("audio_path",),
   audio_path=A("audio", "file", "music file"), either=("volume_db", "loudness"),
   volume_db=A(about="volume setting in dB; -18 when neither this nor loudness is given"),
   loudness=A(about="play it this loud, in LUFS, however loud the file is; instead of volume_db"),
   example={"audio": "song.mp3", "at": 0, "loudness": -30})
op("sfx.add", audio_ops.add_sfx, "Place a sound effect.", pos=("sfx_query_or_path",),
   sfx_query_or_path=A("sfx", "text", "cue such as pop, whoosh, impact; a catalog search; or a file"),
   volume_db=A(about="level in dB; the profile's cue level when omitted"), speed=A(about="play faster or slower"),
   example={"sfx": "pop", "at": 3.2})

# ----------------------------------------------------------------------
# Callouts and comedy
# ----------------------------------------------------------------------
op("callout.add", gag_ops.callout, pos=("point",), point=A(type="focus", about="what to point at"),
   kind=A(about="shape", choices=gag_ops.CALLOUTS),
   angle=A(about="direction the arrow points, degrees counterclockwise from right"),
   size=A(about="share of the frame height"), poke=A(about="make the arrow jab at the target"),
   example={"point": [0.62, 0.4], "at": 6, "text": "this guy"})
op("gag.meme", gag_ops.meme, pos=("media_path",),
   layout=A(about="placement", choices=("center", "left", "right", "corner", "full")),
   position=A(about="exact place, instead of a layout; the size still comes from layout or scale"),
   keep_audio=A(about="play the meme's own sound; on when it has any"), motion=A(about="entrance", choices=look_ops.ENTRANCES),
   example={"media": "reaction.png", "at": 7.1, "duration": 1.2})
op("gag.fast_talk", gag_ops.fast_talk, pos=("selector",), speed=A(about="how much faster"),
   duration=A(about="how much of the clip; all of it when omitted"), example={"target": "@4", "speed": 1.6})
op("gag.rewind", gag_ops.rewind, pos=("selector",), speed=A(about="how fast to rewind"),
   duration=A(about="how much of the clip; all of it when omitted"), example={"target": "lane:1@2"})
op("gag.freeze", gag_ops.freeze_label, pos=("selector",), hold=A(type="duration", about="how long to stay frozen"),
   example={"target": "@2", "at": 1.5, "text": "yep, that's me"})
op("gag.replay", gag_ops.instant_replay, pos=("selector",), length=A(type="duration", about="how much to show again"),
   speed=A(about="playback speed"), example={"target": "@2", "length": 1.2})
op("gag.smash_zoom", gag_ops.smash_zoom, pos=("selector",), steps=A(about="size at each jump"),
   step_dur=A(about="seconds between jumps"), example={"target": "@3", "at": 0.5, "focus": [0.5, 0.35]})
op("gag.dramatic_zoom", gag_ops.dramatic_zoom, pos=("selector",), scale=A(type="number", about="how far to zoom"),
   duration=A(about="how much of the clip; all of it when omitted"), cut_music=A(about="silence the music"),
   example={"target": "@5", "text": "he was never seen again"})
op("gag.card_stack", gag_ops.card_stack, pos=("media",), media=A(type="files", about="images in order"),
   every=A(type="duration", about="time between cards"), hold=A(type="duration", about="time after the last card"),
   scale=A(type="number", about="size of each card"), spread=A(about="how far apart, 0 to 1"), tilt=A(about="largest angle in degrees"),
   example={"media": ["comment1.png", "comment2.png"], "at": 15})

# ----------------------------------------------------------------------
# Whole-section macros
# ----------------------------------------------------------------------
op("montage.beat", montage_ops.beat_montage, pos=("media",),
   media=A(type="files", about="shots in order; in a plan each may be {file, in, region}"),
   music_in=A(about="seconds into the song to start"), beats_per_cut=A(about="beats per shot, repeated"),
   after_drop=A(about="beats per shot after the drop"), align_drop=A(about="land a cut on the song's drop"),
   velocity=A(about="speed-ramp each shot"), fast=A(about="speed of the rush"), slow=A(about="speed of the glide"),
   accents=A(about=f"effects used in turn on the cuts: {', '.join(montage_ops.ACCENTS)}"),
   accent_every=A(about="use an accent on every Nth cut"), framing=A(about="how shots fill the frame", choices=montage_ops.FRAMINGS),
   drop_look=A(about="look for the shot on the drop; none for no look"), impact_sfx=A(about="sound on the drop; none for silence"),
   music_db=A(about="music level in dB"), shots=A(about="number of shots; one per file when omitted"),
   example={"media": ["a.mov", "b.mov", "c.mov"], "music": "song.mp3", "shots": 24})
op("viral.jump_cut", viral_ops.viral_jump_cut, "Cut silences out of a talking clip, with alternating zooms.", pos=("selector",),
   noise_db=A(about="quieter than this counts as silence"), min_silence=A(about="shortest silence to cut, in seconds"),
   pad=A(about="seconds of silence to keep around speech"), punch_in_scale=A("punch_scale", about="size of the zoomed parts"),
   alternate_zoom=A("zoom", about="zoom in on every other part"), example={"target": "@0"})
op("viral.punch_moment", viral_ops.viral_punch_moment, "Zoom punch, shake, flash, text, and hit sound at once.", pos=(),
   target_selector=A(about="clip to punch; the one at that time when omitted"),
   peak_scale=A("peak", about="largest size"), settle_scale=A("settle", about="size it lands on"),
   shake_style=A("shake", about="kind of shake", choices=("subtle", "handheld", "impact", "earthquake", "rage", "none")),
   flash=A(about="white flash"), flash_color=A(type="color", about="flash color"),
   title_duration=A(about="how long the text stays"), text_style=A("style", about="named text style"),
   example={"at": 12.3, "text": "BOOM"})
op("viral.broll_insert", viral_ops.viral_broll_insert, "Overlay B-roll with an entrance, slow movement, shadow, and sound.", pos=("media_path",),
   motion=A(about="entrance", choices=(*look_ops.ENTRANCES, "ken-burns")), drift=A(about="keep moving slowly"),
   effect=A(about="video effect; none for no effect"), scale=A(type="number"), example={"media": "shot.png", "at": 5, "duration": 2.5})
op("viral.speed_whoosh", viral_ops.viral_speed_whoosh, "Speed up through the middle of a clip with a whoosh.", pos=("selector",),
   fast_rate=A("rate", about="top speed"), example={"target": "@1", "rate": 4})
op("viral.censor_bleep", viral_ops.viral_censor_bleep, "Bleep and pixelate a moment.", pos=("selector",),
   pixelate=A(about="also pixelate the picture"), example={"target": "@0", "at": 2.1, "duration": 0.35})
op("viral.montage", viral_ops.viral_montage, "Plain montage with transitions; use montage.beat for music edits.", pos=("media_paths",),
   media_paths=A("media", "files", "shots in order"), clip_duration=A(about="length of each shot"),
   sync_to_beats=A("beat_sync", about="round shot lengths to the beat"), transition=A(about="transition between shots; none for cuts"),
   transition_duration=A(about="length of each transition"), ken_burns=A(about="slow zoom on each shot"),
   example={"media": ["a.mov", "b.mov"], "clip_duration": 1.5})

# ----------------------------------------------------------------------
# Markers
# ----------------------------------------------------------------------
op("marker.add", marker_ops.add_marker, "Add a marker.", pos=("value",), hidden=("completed", "timeline_mode"),
   value=A(about="marker text"), target_selector=A(about="clip to mark; the one at that time when omitted"),
   todo=A(about="make it a to-do"), example={"value": "fix this", "at": 10})
op("marker.chapter", marker_ops.add_chapter_marker, "Add a YouTube chapter marker.", pos=("value",), hidden=("poster_offset", "timeline_mode"),
   value=A(about="chapter name"), target_selector=A(about="clip to mark; the one at that time when omitted"),
   example={"value": "Intro", "at": 0})
op("marker.keyword", marker_ops.add_keyword, "Tag a clip with keywords.", pos=("target_selector", "keywords"),
   keywords=A(about="comma-separated"), example={"target": "@0", "keywords": "gameplay"})
op("marker.note", marker_ops.set_note, "Attach a note to a clip or the project.", pos=("text",),
   target_selector=A(about="clip; the project when omitted"), text=A(about="note"), example={"text": "needs a retake", "target": "@2"})


# ----------------------------------------------------------------------
# Calling
# ----------------------------------------------------------------------
@dataclass
class Result:
    value: Any
    from_profile: dict[str, Any]


def find_op(name: Any) -> Op:
    key = ALIASES.get(str(name), str(name))
    if key in OPS:
        return OPS[key]
    near = suggest(str(name), OPS)
    raise FcpCliError(
        f"Unknown operation {name!r}",
        code="unknown_op",
        hint=(f"Did you mean {', '.join(near)}? " if near else "") + "List operations with: fcp-cli schema",
    )


def _numbers(raw: Any, count: int | None, what: str) -> tuple[float, ...]:
    parts = [p for p in re.split(r"[,\s]+", raw.strip()) if p] if isinstance(raw, str) else raw
    if isinstance(parts, (int, float)):
        parts = [parts]
    try:
        out = tuple(float(p) for p in parts)
    except (TypeError, ValueError):
        raise FcpCliError(f"{what} must be numbers, got {raw!r}", code="bad_param_type") from None
    if count is not None and len(out) != count:
        raise FcpCliError(f"{what} needs {count} numbers, got {len(out)}: {raw!r}", code="bad_param_type")
    return out


def _coerce(op_: Op, arg: Arg, raw: Any) -> Any:
    """Turn a command-line string or JSON value into what the function expects."""
    what = f"{op_.name}: {arg.name}"
    if raw is None and arg.can_be_none:
        return None
    if raw == "none" and arg.can_be_none and arg.default is not None and "none" not in arg.choices:
        return None  # switches off an optional sound, look, or transition
    if arg.choices and raw not in arg.choices:
        near = suggest(str(raw), arg.choices)
        raise FcpCliError(
            f"{what} cannot be {raw!r}",
            code="bad_choice",
            hint=(f"Did you mean {near[0]}? " if near else "") + f"Use one of: {', '.join(arg.choices)}",
        )
    bad = FcpCliError(f"{what} must be {arg.type}, got {raw!r}", code="bad_param_type", hint=TYPE_ABOUT.get(arg.type))
    if arg.type == "bool":
        if isinstance(raw, bool):
            return raw
        raise bad
    if arg.type in ("int", "number"):
        if isinstance(raw, bool):
            raise bad
        try:
            return int(raw) if arg.type == "int" else float(raw)
        except (TypeError, ValueError):
            raise bad from None
    if arg.type in ("point", "focus"):
        return _numbers(raw, 2, what)
    if arg.type == "scale":
        nums = _numbers(raw, None, what)
        if len(nums) not in (1, 2):
            raise bad
        return nums[0] if len(nums) == 1 else nums
    if arg.type in ("rect", "region"):
        return _numbers(raw, 4, what)
    if arg.type in ("numbers", "ints"):
        nums = _numbers(raw, None, what)
        return [int(n) for n in nums] if arg.type == "ints" else list(nums)
    if arg.type == "times":
        return raw.split(",") if isinstance(raw, str) else list(raw) if isinstance(raw, (list, tuple)) else [raw]
    if arg.type == "words":
        return [w.strip() for w in raw.split(",") if w.strip()] if isinstance(raw, str) else list(raw)
    if arg.type == "files":
        return [raw] if isinstance(raw, (str, dict)) else list(raw)
    if arg.type == "map":
        if isinstance(raw, dict):
            return raw
        pairs = [raw] if isinstance(raw, str) else raw
        if not all(isinstance(p, str) and "=" in p for p in pairs):
            raise bad
        return {k.strip(): v.strip() for k, v in (p.split("=", 1) for p in pairs)}
    if arg.type == "json":
        value = json.loads(raw) if isinstance(raw, str) else raw
        # Point lists arrive as JSON lists; the functions expect tuples.
        if isinstance(value, list) and arg.param in ("points", "keyframes", "intervals"):
            return [tuple(v) for v in value]
        if isinstance(value, dict) and arg.param == "keyframed_params":
            return {k: [tuple(p) for p in v] for k, v in value.items()}
        return value
    if raw is None or (isinstance(raw, (dict, list, bool)) and arg.type != "words_file"):
        raise bad
    return raw


def bind(op_: Op, params: dict[str, Any]) -> tuple[dict[str, Any], dict[str, Any]]:
    """Check names and types. Returns ``(function arguments, values taken from the profile)``."""
    by_name = {n: a for a in op_.args for n in (a.name, *a.aliases)}
    negatives = {a.negative.replace("-", "_"): a for a in op_.args if a.negative}
    given: dict[str, Any] = {}

    def take(source: dict[str, Any], fresh: bool) -> dict[str, Any]:
        used: dict[str, Any] = {}
        for raw_key, value in source.items():
            key = str(raw_key).replace("-", "_").lstrip("_")
            arg = by_name.get(key)
            if arg is None and key in negatives:
                arg = negatives[key]
                value = not value
            if arg is None:
                names = [a.name for a in op_.args]
                near = suggest(key, names)
                raise FcpCliError(
                    f"{op_.name} has no parameter {raw_key!r}",
                    code="unknown_param",
                    hint=(f"Did you mean {near[0]}? " if near else "") + f"Parameters: {', '.join(names)}",
                )
            if arg.param in given:
                if fresh:
                    raise FcpCliError(f"{op_.name}: {arg.name} was given twice", code="duplicate_param")
                continue
            given[arg.param] = _coerce(op_, arg, value)
            used[arg.name] = value
        return used

    take(params, True)
    mine = profiles.active().defaults_for(op_.name)
    if any(name in given for name in op_.either):
        mine = {k: v for k, v in mine.items() if k not in op_.either}
    from_profile = take(mine, False)
    missing = [a.name for a in op_.args if a.required and a.param not in given]
    if missing:
        raise FcpCliError(
            f"{op_.name} needs {', '.join(missing)}",
            code="missing_param",
            hint=f"See: fcp-cli schema {op_.name}",
        )
    return given, from_profile


def call_op(doc: FCPDocument, name: str, params: dict[str, Any]) -> Result:
    """Run one operation. Order of precedence: given value, profile default, built-in default."""
    op_ = find_op(name)
    kwargs, from_profile = bind(op_, params)
    return Result(op_.fn(doc, **kwargs), from_profile)


# ----------------------------------------------------------------------
# Descriptions
# ----------------------------------------------------------------------
def _plain(value: Any) -> Any:
    return list(value) if isinstance(value, tuple) else value


def cli_example(op_: Op) -> str:
    import shlex

    words = ["fcp-cli", *op_.cli, "video.fcpxml"]

    def fmt(arg: Arg, value: Any) -> list[str]:
        if arg.type in ("files", "times"):
            return [str(v) for v in value]
        if arg.type == "json":
            return [json.dumps(value)]
        if isinstance(value, (list, tuple)):
            return [",".join(str(v) for v in value)]
        return [str(value)]

    for arg in op_.args:
        if arg.positional and arg.name in op_.example:
            words += fmt(arg, op_.example[arg.name])
    for arg in op_.args:
        if arg.positional or arg.name not in op_.example:
            continue
        value = op_.example[arg.name]
        if arg.type == "bool":
            words.append(arg.flag if value else f"--{arg.negative or 'no-' + arg.name.replace('_', '-')}")
        else:
            words += [arg.flag, *fmt(arg, value)]
    return " ".join(shlex.quote(w) for w in words)


def describe_op(name: str) -> dict[str, Any]:
    """Everything needed to call an operation, with the active profile's defaults applied."""
    op_ = find_op(name)
    mine = profiles.active().defaults_for(op_.name)
    params: dict[str, Any] = {}
    types: dict[str, str] = {}
    for a in op_.args:
        info: dict[str, Any] = {"type": a.type, "about": a.about}
        if a.required:
            info["required"] = True
        if a.name in mine or a.param in mine:
            info["default"] = mine.get(a.name, mine.get(a.param))
            info["default_from"] = "profile"
        elif a.default is not None:
            info["default"] = _plain(a.default)
        if a.choices:
            info["choices"] = list(a.choices)
        info["flag"] = "(positional)" if a.positional else a.flag
        if a.type == "bool":
            info["flag"] = f"{a.flag} / --{a.negative or 'no-' + a.name.replace('_', '-')}"
        params[a.name] = info
        if a.type in TYPE_ABOUT:
            types[a.type] = TYPE_ABOUT[a.type]
    return {
        "op": op_.name,
        "about": op_.about,
        "params": params,
        "types": types,
        "cli_example": cli_example(op_),
        "plan_example": {"op": op_.name, **op_.example},
    }


def list_ops(group: str | None = None) -> list[dict[str, str]]:
    groups = sorted({o.group for o in OPS.values()})
    if group is not None and group not in groups:
        raise NotFoundError(f"Unknown group {group!r}", code="unknown_group", hint=f"Groups: {', '.join(groups)}")
    return [{"op": o.name, "about": o.about} for o in OPS.values() if group in (None, o.group)]

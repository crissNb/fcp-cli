"""Compare two versions of an edit by what is in them.

A project that was changed in Final Cut Pro comes back with new layers, new roles, and
clips without the ids ``fcp-cli`` gave out. Clips are therefore matched by their file (or
text) and by the part of it they show, first along the main storyline and then everywhere
else, relative to where the storyline moved. What is left is what a person decided to change.
"""

from __future__ import annotations

from bisect import bisect_right
from dataclasses import dataclass
from pathlib import Path
import re
from statistics import median
from typing import Any
import unicodedata

from fcp_cli.core.document import FCPDocument, is_silent
from fcp_cli.core.geometry import parse_pair, pct_to_px, read_curve
from fcp_cli.core.roles import misnamed_sounds, volume_setting, written_role
from fcp_cli.core.selectors import ResolvedClip, collect_clips
from fcp_cli.ops.audit_ops import _items, audit

SAME = 0.05  # seconds; less is rounding to frames
NEAR = 2.0  # a clip this close to its expected place is the same clip, moved
SWAP = 0.35  # one thing gone and another there, this close together, is a replacement
MIN_OVERLAP = 0.1  # seconds of the same source two clips must share


@dataclass(eq=False)
class _Clip:
    clip: ResolvedClip
    key: str
    kind: str  # picture, text, speech, music, or effects
    still: bool
    sounds: bool  # the file has sound
    at: float
    seconds: float
    start: float

    @property
    def end(self) -> float:
        return self.at + self.seconds

    @property
    def el(self):  # noqa: ANN201
        return self.clip.element


def _read(doc: FCPDocument) -> list[_Clip]:
    assets = {a.attrib["id"]: a for a in doc.resources.findall("asset")}
    clips = collect_clips(doc.sequence)
    named_wrong = misnamed_sounds(doc, clips)
    kinds = {id(i.el): i.kind for i in _items(doc)}
    out: list[_Clip] = []
    for c in clips:
        el = c.element
        if el.tag in ("gap", "transition"):
            continue
        asset = assets.get(el.attrib.get("ref", ""))
        if el.tag in ("title", "caption"):
            key = "text:" + " ".join("".join("".join(t.itertext()) for t in el.findall("text")).split())
        elif asset is not None:
            key = "file:" + Path(doc.get_asset_media_path(asset.attrib["id"]) or c.name).name
        else:
            key = f"{el.tag}:{c.name}"
        kind = kinds.get(id(el), "picture")
        if kind == "sound":
            role = named_wrong.get(id(el)) or written_role(el)
            kind = role if role in ("music", "effects") else "speech"
        length = asset.attrib.get("duration", "0s") if asset is not None else "0s"
        out.append(_Clip(c, unicodedata.normalize("NFC", key), kind, asset is None or length in ("0s", "0/1s") or el.tag == "video",
                         asset is not None and asset.attrib.get("hasAudio") == "1",
                         c.timeline_offset.to_seconds(), c.duration.to_seconds(), c.start.to_seconds()))
    return out


def _shared(a: _Clip, b: _Clip) -> float:
    """Seconds of the same source both clips show; 0 when they are different things."""
    if a.key != b.key:
        return 0.0
    if a.still or b.still:
        return max(min(a.seconds, b.seconds), MIN_OVERLAP * 1.01)
    return max(0.0, min(a.start + a.seconds, b.start + b.seconds) - max(a.start, b.start))


def _align(a: list[_Clip], b: list[_Clip]) -> list[tuple[_Clip, _Clip]]:
    """Pair storyline clips in order so that the most seconds of source match."""
    best = [[0.0] * (len(b) + 1) for _ in range(len(a) + 1)]
    shared: dict[tuple[int, int], float] = {}
    for i in range(len(a) - 1, -1, -1):
        for j in range(len(b) - 1, -1, -1):
            s = _shared(a[i], b[j])
            if s > MIN_OVERLAP:
                shared[i, j] = s
            best[i][j] = max(best[i + 1][j], best[i][j + 1], best[i + 1][j + 1] + s if s > MIN_OVERLAP else 0.0)
    pairs, i, j = [], 0, 0
    while i < len(a) and j < len(b):
        if (i, j) in shared and best[i][j] == best[i + 1][j + 1] + shared[i, j]:
            pairs.append((a[i], b[j]))
            i, j = i + 1, j + 1
        elif best[i][j] == best[i + 1][j]:
            i += 1
        else:
            j += 1
    return pairs


def _offset(a: _Clip, b: _Clip) -> float:
    """How far the same moment of the source moved on the timeline."""
    return b.at - a.at if a.still or b.still else (b.at - b.start) - (a.at - a.start)


class _Places:
    """Where a time of the old edit is found in the new one."""

    def __init__(self, pairs: list[tuple[_Clip, list[_Clip]]]) -> None:
        self.steps = sorted((a.at if a.still else max(a.at, a.at + p.start - a.start), _offset(a, p)) for a, pieces in pairs for p in pieces)
        self.starts = [s[0] for s in self.steps]

    def __call__(self, t: float) -> float:
        if not self.steps:
            return t
        return t + self.steps[max(0, bisect_right(self.starts, t + 0.02) - 1)][1]


def _match(old: list[_Clip], new: list[_Clip]) -> tuple[list[tuple[_Clip, list[_Clip]]], list[_Clip], list[_Clip], _Places]:
    spine = _align([c for c in old if c.clip.lane == 0], [c for c in new if c.clip.lane == 0])
    found = {id(a): [b] for a, b in spine}
    taken = {id(b) for _, b in spine}

    def join_pieces(among: list[_Clip]) -> None:
        """A clip that was cut comes back as several, one after the other."""
        more = True
        while more:
            more = False
            for b in among:
                if id(b) in taken or b.still:
                    continue
                for a in old:
                    pieces = found.get(id(a), [])
                    if a.key == b.key and _shared(a, b) >= 0.8 * b.seconds and any(abs(b.at - p.end) <= NEAR or abs(p.at - b.end) <= NEAR for p in pieces):
                        pieces.append(b)
                        taken.add(id(b))
                        more = True
                        break

    join_pieces([c for c in new if c.clip.lane == 0])
    place = _Places([(a, found[id(a)]) for a in old if id(a) in found])

    def distance(a: _Clip, b: _Clip) -> float:
        here = place(a.at)
        return min(abs(b.at - here), abs(_offset(a, b) - (here - a.at)))

    near = sorted(
        ((distance(a, b) + abs(a.seconds - b.seconds) / 20 + abs(a.clip.lane - b.clip.lane) / 1000, i, j)
         for i, a in enumerate(old) if id(a) not in found
         for j, b in enumerate(new) if id(b) not in taken and _shared(a, b) > MIN_OVERLAP and distance(a, b) <= NEAR),
    )
    for _, i, j in near:
        if id(old[i]) not in found and id(new[j]) not in taken:
            found[id(old[i])] = [new[j]]
            taken.add(id(new[j]))

    # Something used once on both sides is the same thing, however far it moved.
    left, right = [c for c in old if id(c) not in found], [c for c in new if id(c) not in taken]
    for a in left:
        same = [b for b in right if b.key == a.key]
        if len(same) == 1 and sum(c.key == a.key for c in left) == 1:
            found[id(a)] = same
            taken.add(id(same[0]))

    join_pieces(new)
    pairs = [(a, sorted(found[id(a)], key=lambda c: c.at)) for a in old if id(a) in found]
    return pairs, [c for c in old if id(c) not in found], [c for c in new if id(c) not in taken], place


def _volume(c: _Clip) -> float:
    return -96.0 if is_silent(c.el) else volume_setting(c.el)


def _fade(c: _Clip, name: str) -> float:
    fade = c.el.find(f"adjust-volume/param/{name}")
    if fade is None:
        return 0.0
    top, _, bottom = fade.attrib.get("duration", "0s").removesuffix("s").partition("/")
    return float(top) / float(bottom or 1)


def _effects(c: _Clip) -> list[str]:
    return sorted(f.attrib.get("name", "") for f in [*c.el.findall("filter-video"), *c.el.findall("filter-audio")])


def _is_cropped(c: _Clip) -> bool:
    crop = c.el.find("adjust-crop")
    return crop is not None and any(float(v) for part in crop for v in part.attrib.values() if re.fullmatch(r"-?[\d.]+", v))


def _changes(doc: FCPDocument, a: _Clip, pieces: list[_Clip], place: _Places) -> dict[str, Any]:
    b, out = pieces[0], {}
    total = sum(p.seconds for p in pieces)
    moved = b.at - place(a.at)
    if not a.still and abs(moved) > SAME and abs(b.start - a.start) > SAME:
        moved = _offset(a, b) - (place(a.at) - a.at)  # trimming the start is not moving
    if abs(moved) > SAME and b.clip.lane != 0:
        out["moved"] = round(moved, 2)
    if abs(total - a.seconds) > SAME:
        out["seconds"] = [round(a.seconds, 2), round(total, 2)]
    if not a.still and abs(b.start - a.start) > SAME:
        out["in"] = [round(a.start, 2), round(b.start, 2)]
    if len(pieces) > 1:
        out["pieces"] = len(pieces)
    if a.sounds and b.sounds and abs(_volume(a) - _volume(b)) >= 0.5:
        out["volume_db"] = [round(_volume(a), 1), round(_volume(b), 1)]
    if b.el.find("adjust-volume/param/keyframeAnimation") is not None and a.el.find("adjust-volume/param/keyframeAnimation") is None:
        out["volume_curve"] = True
    for name, label, last in (("fadeIn", "fade_in", b), ("fadeOut", "fade_out", pieces[-1])):
        if abs(_fade(a, name) - _fade(last, name)) > 0.1:
            out[label] = [round(_fade(a, name), 2), round(_fade(last, name), 2)]
    ta, tb = a.el.find("adjust-transform"), b.el.find("adjust-transform")
    animated = [t is not None and any(read_curve(t, n) for n in ("scale", "position", "rotation")) for t in (ta, tb)]
    if animated[0] != animated[1]:
        out["animated"] = animated
    elif not animated[0]:
        sa, sb = (parse_pair(t.attrib.get("scale") if t is not None else None, (1.0, 1.0))[0] for t in (ta, tb))
        pa, pb = (pct_to_px(doc, parse_pair(t.attrib.get("position") if t is not None else None, (0.0, 0.0))) for t in (ta, tb))
        if abs(sa - sb) > 0.005:
            out["scale"] = [round(sa, 3), round(sb, 3)]
        if max(abs(pa[0] - pb[0]), abs(pa[1] - pb[1])) > 1:
            out["position"] = [[round(v) for v in pa], [round(v) for v in pb]]
    if _is_cropped(a) != _is_cropped(b):
        out["cropped"] = [_is_cropped(a), _is_cropped(b)]
    if (a.el.find("timeMap") is None) != (b.el.find("timeMap") is None):
        out["retimed"] = [a.el.find("timeMap") is not None, b.el.find("timeMap") is not None]
    if _effects(a) != _effects(b):
        out["effects"] = [_effects(a), _effects(b)]
    if (a.el.attrib.get("enabled") == "0") != (b.el.attrib.get("enabled") == "0"):
        out["enabled"] = [a.el.attrib.get("enabled") != "0", b.el.attrib.get("enabled") != "0"]
    return out


def _entry(doc: FCPDocument, c: _Clip) -> dict[str, Any]:
    out: dict[str, Any] = {"at": round(c.at, 2), "kind": c.kind, "name": c.clip.name, "seconds": round(c.seconds, 2)}
    if c.key.startswith("text:"):
        out["text"] = c.key[5:]
    elif c.key.startswith("file:"):
        out["file"] = c.key[5:]
    if c.sounds and _volume(c) > -90:
        out["volume_db"] = round(_volume(c), 1)
    tr = c.el.find("adjust-transform")
    if c.kind == "picture" and tr is not None:
        scale, position = parse_pair(tr.attrib.get("scale"), (1.0, 1.0)), pct_to_px(doc, parse_pair(tr.attrib.get("position"), (0.0, 0.0)))
        if abs(scale[0] - 1) > 0.005:
            out["scale"] = round(scale[0], 3)
        if any(abs(v) > 1 for v in position):
            out["position"] = [round(v) for v in position]
    return out


def compare(before: FCPDocument, after: FCPDocument) -> dict[str, Any]:
    """What changed between two versions of an edit, and what that says about the person's habits."""
    old, new = _read(before), _read(after)
    pairs, gone, fresh, place = _match(old, new)

    shifts: list[dict[str, float]] = []
    total = 0.0
    for a, pieces in pairs:
        if a.clip.lane != 0:
            continue
        for p in pieces:
            moved = _offset(a, p)
            if abs(moved - total) > SAME:
                at = a.at if a.still else max(a.at, a.at + p.start - a.start)
                shifts.append({"at": round(at, 2), "by": round(moved - total, 2)})
                total = moved

    changed = []
    for a, pieces in pairs:
        if changes := _changes(after, a, pieces, place):
            changed.append({"at": round(pieces[0].at, 2), "was_at": round(a.at, 2), "kind": a.kind, "name": a.clip.name, "changes": changes})

    replaced = []
    for a in list(gone):
        group = ("speech", "music", "effects") if a.kind in ("speech", "music", "effects") else (a.kind,)
        near = [b for b in fresh if b.kind in group and abs(b.at - place(a.at)) <= SWAP]
        if near:
            b = min(near, key=lambda c: (c.kind != a.kind, abs(c.at - place(a.at))))
            gone.remove(a)
            fresh.remove(b)
            replaced.append({"at": round(b.at, 2), "before": _entry(before, a), "after": _entry(after, b)})

    habits: dict[str, Any] = {}
    for kind in ("picture", "text", "speech", "music", "effects"):
        was, now = [c for c in old if c.kind == kind], [c for c in new if c.kind == kind]
        if not was and not now:
            continue
        habits[kind] = {"clips": [len(was), len(now)], "median_seconds": [round(median(c.seconds for c in g), 2) if g else None for g in (was, now)]}
        if kind in ("speech", "music", "effects"):
            heard = [(a, p[0]) for a, p in pairs if a.kind == kind and _volume(a) > -90 and _volume(p[0]) > -90]
            habits[kind]["median_volume_db"] = [round(median(_volume(c) for c in g), 1) if g else None for g in (was, now)]
            if heard:
                habits[kind]["volume_change_db"] = round(median(_volume(b) - _volume(a) for a, b in heard), 1)

    was, now = audit(before)["measured"], audit(after)["measured"]
    changed.sort(key=lambda c: c["at"])
    replaced.sort(key=lambda c: c["at"])
    return {
        "measured": {k: [was.get(k), now.get(k)] for k in {**was, **now}},
        "habits": habits,
        "shifts": shifts,
        "changed": changed,
        "replaced": replaced,
        "removed": [_entry(before, c) for c in gone],
        "added": [_entry(after, c) for c in fresh],
        "unchanged": len(pairs) - len(changed),
    }


def describe(res: dict[str, Any]) -> str:
    """The comparison as lines to read, in the order of the timeline."""
    def show(v: Any) -> str:
        return f"{v[0]} -> {v[1]}" if isinstance(v, list) and len(v) == 2 else str(v)

    def what(e: dict[str, Any]) -> str:
        extra = "".join(f", {k.replace('_', ' ')} {e[k]}" for k in ("volume_db", "scale", "position") if k in e)
        return f"{e['kind']} {e.get('text') or e.get('file') or e['name']!r} ({e['seconds']}s{extra})"

    lines = [(c["at"], f"~ {c['name']!r}: " + ", ".join(f"{k.replace('_', ' ')} {show(v)}" for k, v in c["changes"].items())) for c in res["changed"]]
    lines += [(r["at"], f"= {what(r['before'])} became {what(r['after'])}") for r in res["replaced"]]
    lines += [(c["at"], f"- {what(c)}") for c in res["removed"]]
    lines += [(c["at"], f"+ {what(c)}") for c in res["added"]]
    head = [f"{k}: {show(v)}" for k, v in res["measured"].items() if v[0] != v[1]]
    return "\n".join([*head, *(f"{at:8.2f}  {line}" for at, line in sorted(lines)), f"{res['unchanged']} clips are the same"])

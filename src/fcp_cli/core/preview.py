"""Draw the timeline without Final Cut Pro, so an edit can be looked at while it is made.

``scene`` works out what is on screen at one moment. ``render_sheet`` takes the
frames from the source files with ffmpeg and puts them together with macOS's own
drawing tools. Placement, size, cropping, speed, and text are followed; most effects
and all transitions are not, and are listed instead.
"""

from __future__ import annotations

from concurrent.futures import ThreadPoolExecutor
import json
import math
from pathlib import Path
import platform
import shutil
import subprocess
import tempfile
from typing import Any
from urllib.parse import unquote, urlparse
import xml.etree.ElementTree as ET

from fcp_cli.core.document import FCPDocument
from fcp_cli.core.errors import FcpCliError, ToolError
from fcp_cli.core.media import MediaInfo
from fcp_cli.core.geometry import parse_pair, read_curve, sample_curve, source_size
from fcp_cli.core.selectors import ResolvedClip, collect_clips
from fcp_cli.core.timecode import RationalTime

STILLS = {".png", ".jpg", ".jpeg", ".heic", ".tif", ".tiff", ".gif", ".webp", ".bmp"}
# Effects with a close enough ffmpeg equivalent.
DRAWN = {
    "black & white": "hue=s=0",
    "gaussian": "gblur=sigma={amount}",
    "vignette": "vignette",
    "sepia": "colorchannelmixer=.393:.769:.189:0:.349:.686:.168:0:.272:.534:.131",
    "invert": "negate",
    "sharpen": "unsharp=5:5:1.2",
}


def pick_times(duration: float, *, count: int = 12, begin: float = 0.0, end: float | None = None) -> list[float]:
    """The middle of ``count`` equal parts of a time range."""
    stop = min(duration, end) if end is not None else duration
    if stop <= begin:
        raise FcpCliError(f"Nothing to show between {begin:g}s and {stop:g}s; the timeline is {duration:g}s long")
    step = (stop - begin) / count
    return [round(begin + step * (i + 0.5), 3) for i in range(count)]


def _file(asset: ET.Element) -> str:
    rep = asset.find("media-rep")
    src = rep.attrib.get("src", "") if rep is not None else asset.attrib.get("src", "")
    return unquote(urlparse(src).path)


def _source_time(clip: ResolvedClip, t: float, asset: ET.Element) -> float:
    local = clip.start.to_seconds() + t - clip.timeline_offset.to_seconds()
    tm = clip.element.find("timeMap")
    if tm is not None:
        pts = sorted((RationalTime.parse(p.attrib["time"]).to_seconds(), RationalTime.parse(p.attrib["value"]).to_seconds()) for p in tm.findall("timept"))
        for (t0, v0), (t1, v1) in zip(pts, pts[1:]):
            if t0 <= local <= t1:
                local = v0 + (v1 - v0) * (local - t0) / (t1 - t0) if t1 > t0 else v1
                break
        else:
            if pts:
                local = pts[0][1] if local < pts[0][0] else pts[-1][1]
    return max(0.0, local - RationalTime.parse(asset.attrib.get("start", "0s")).to_seconds())


def _transform(doc: FCPDocument, el: ET.Element, at: RationalTime) -> dict[str, float]:
    h = doc.canvas_size[1]
    out = {"x": 0.0, "y": 0.0, "sx": 1.0, "sy": 1.0, "rotation": 0.0, "opacity": 1.0}
    tr = el.find("adjust-transform")
    if tr is not None and tr.attrib.get("enabled", "1") == "1":
        x, y = sample_curve(read_curve(tr, "position"), at, parse_pair(tr.attrib.get("position"), (0.0, 0.0)))
        sx, sy = sample_curve(read_curve(tr, "scale"), at, parse_pair(tr.attrib.get("scale"), (1.0, 1.0)))
        (rot,) = sample_curve(read_curve(tr, "rotation"), at, (float(tr.attrib.get("rotation", 0)),))
        out.update(x=x * h / 100, y=y * h / 100, sx=sx, sy=sy, rotation=rot)
    bl = el.find("adjust-blend")
    if bl is not None:
        (out["opacity"],) = sample_curve(read_curve(bl, "amount"), at, (float(bl.attrib.get("amount", 1)),))
    return out


def _crop(doc: FCPDocument, clip: ResolvedClip, t: float) -> tuple[list[float], bool]:
    """Visible part of the source as ``[left, top, right, bottom]`` shares, and whether it fills the frame."""
    ac = clip.element.find("adjust-crop")
    if ac is None or ac.attrib.get("enabled", "1") != "1":
        return [0.0, 0.0, 1.0, 1.0], False
    w, h = source_size(doc, clip.element)

    def share(rect: ET.Element) -> list[float]:
        v = {k: float(rect.attrib.get(k, 0)) / 100 for k in ("left", "top", "right", "bottom")}
        return [v["left"] * h / w, v["top"], 1 - v["right"] * h / w, 1 - v["bottom"]]

    pans = ac.findall("pan-rect")
    if len(pans) == 2:
        k = (t - clip.timeline_offset.to_seconds()) / max(0.001, clip.duration.to_seconds())
        return [a + (b - a) * k for a, b in zip(share(pans[0]), share(pans[1]))], True
    for tag in ("trim-rect", "crop-rect"):
        rect = ac.find(tag)
        if rect is not None:
            return share(rect), tag == "crop-rect"
    return [0.0, 0.0, 1.0, 1.0], False


def _effects(el: ET.Element) -> tuple[list[str], list[str]]:
    drawn, skipped = [], []
    for fx in el.iterfind("filter-video"):
        name = fx.attrib.get("name", "effect")
        if fx.attrib.get("enabled", "1") == "0":
            continue
        known = next((f for k, f in DRAWN.items() if k in name.lower()), None)
        if known is None:
            skipped.append(name)
            continue
        amount = next((float(p.attrib["value"].split()[0]) for p in fx.findall("param") if p.attrib.get("name") == "Amount" and p.attrib.get("value")), 50.0)
        drawn.append(known.format(amount=round(amount / 2, 1)))
    return drawn, skipped


def scene(doc: FCPDocument, t: float) -> dict[str, Any]:
    """Everything on screen at ``t``, bottom to top, in canvas pixels from the center."""
    w, h = doc.canvas_size
    assets = {a.attrib["id"]: a for a in doc.resources.findall("asset")}
    seen = [
        c for c in collect_clips(doc.sequence)
        if c.timeline_offset.to_seconds() <= t + 1e-6 < c.timeline_offset.to_seconds() + c.duration.to_seconds() and c.element.attrib.get("enabled") != "0"
    ]
    items: list[dict[str, Any]] = []
    not_drawn: list[str] = []
    for c in sorted(seen, key=lambda c: c.lane):
        el = c.element
        local = c.start + (RationalTime.from_seconds(t) - c.timeline_offset)
        tr = _transform(doc, el, local)
        if el.tag == "title":
            styles = {d.attrib["id"]: d.find("text-style") for d in el.findall("text-style-def")}
            runs = []
            for run in el.findall("text/text-style"):
                found = styles.get(run.attrib.get("ref", ""))
                st = found.attrib if found is not None else {}
                runs.append({
                    "text": run.text or "", "font": st.get("font", "Helvetica"), "face": st.get("fontFace", "Regular"), "size": float(st.get("fontSize", 60)),
                    "color": st.get("fontColor", "1 1 1 1"), "stroke": st.get("strokeColor"), "stroke_width": abs(float(st.get("strokeWidth", 0))),
                    "shadow": st.get("shadowColor"), "shadow_offset": st.get("shadowOffset", "5 315"), "shadow_blur": float(st.get("shadowBlurRadius", 0)),
                    "align": st.get("alignment", "center"),
                })
            items.append({"kind": "text", "name": c.name, "runs": runs, "x": tr["x"], "y": tr["y"], "scale": tr["sx"], "rotation": tr["rotation"], "opacity": tr["opacity"]})
            continue
        asset = assets.get(el.attrib.get("ref", ""))
        if el.tag in ("gap", "caption", "audio") or el.attrib.get("srcEnable") == "audio":
            continue
        if asset is None:
            not_drawn.append(c.name or el.tag)
            continue
        if asset.attrib.get("hasVideo") != "1":
            continue
        sw, sh = source_size(doc, el)
        conform = el.find("adjust-conform")
        kind = conform.attrib.get("type", "fit") if conform is not None else "fit"
        fit = 1.0 if kind == "none" else (max if kind == "fill" else min)(w / sw, h / sh)
        crop, fills = _crop(doc, c, t)
        bw, bh = sw * fit * tr["sx"], sh * fit * tr["sy"]
        if fills:
            iw, ih = w * tr["sx"], h * tr["sy"]
            x, y = tr["x"], tr["y"]
        else:
            iw, ih = bw * (crop[2] - crop[0]), bh * (crop[3] - crop[1])
            dx, dy = ((crop[0] + crop[2]) / 2 - 0.5) * bw, (0.5 - (crop[1] + crop[3]) / 2) * bh
            turn = math.radians(tr["rotation"])
            x, y = tr["x"] + dx * math.cos(turn) - dy * math.sin(turn), tr["y"] + dx * math.sin(turn) + dy * math.cos(turn)
        filters, skipped = _effects(el)
        not_drawn += [s for s in skipped if s not in not_drawn]
        items.append({
            "kind": "image", "name": c.name, "file": _file(asset), "source_time": round(_source_time(c, t, asset), 4), "x": x, "y": y, "w": iw, "h": ih,
            "crop": crop, "rotation": tr["rotation"], "opacity": tr["opacity"], "filters": filters,
        })
    return {"at": t, "items": items, "not_drawn": not_drawn}


# Runs under osascript. Reads a JSON plan and draws one picture.
_DRAW = r"""
ObjC.import('AppKit');
function run(argv) {
  const plan = JSON.parse(ObjC.unwrap($.NSString.stringWithContentsOfFileEncodingError(argv[0], $.NSUTF8StringEncoding, null)));
  const rgba = s => { const v = s.split(/\s+/).map(Number); return $.NSColor.colorWithSRGBRedGreenBlueAlpha(v[0], v[1], v[2], v.length > 3 ? v[3] : 1); };
  const rep = $.NSBitmapImageRep.alloc.initWithBitmapDataPlanesPixelsWidePixelsHighBitsPerSampleSamplesPerPixelHasAlphaIsPlanarColorSpaceNameBytesPerRowBitsPerPixel(
    null, plan.width, plan.height, 8, 4, true, false, $.NSDeviceRGBColorSpace, 0, 0);
  const ctx = $.NSGraphicsContext.graphicsContextWithBitmapImageRep(rep);
  $.NSGraphicsContext.setCurrentContext(ctx);
  ctx.setImageInterpolation($.NSImageInterpolationHigh);
  $.NSColor.colorWithSRGBRedGreenBlueAlpha(0.16, 0.16, 0.18, 1).setFill;
  $.NSRectFill($.NSMakeRect(0, 0, plan.width, plan.height));
  const cache = {}, missing = {};
  function styled(text, attributes) {
    const out = $.NSMutableAttributedString.alloc.init;
    out.replaceCharactersInRangeWithString($.NSMakeRange(0, 0), text);
    out.setAttributesRange(attributes, $.NSMakeRange(0, out.length));
    return out;
  }
  const image = f => cache[f] || (cache[f] = $.NSImage.alloc.initWithContentsOfFile(f));
  function font(r, size) {
    let d = $.NSFontDescriptor.fontDescriptorWithFontAttributes($({NSFontFamilyAttribute: r.font, NSFontFaceAttribute: r.face}));
    let f = $.NSFont.fontWithDescriptorSize(d, size);
    if (f.isNil() || ObjC.unwrap(f.familyName) !== r.font) {
      f = $.NSFont.fontWithNameSize(r.font, size);
      if (f.isNil()) { missing[r.font] = 1; f = $.NSFont.boldSystemFontOfSize(size); }
    }
    return f;
  }
  function string(runs, k, pass) {
    const out = $.NSMutableAttributedString.alloc.init;
    for (const r of runs) {
      const size = r.size * k, a = $.NSMutableDictionary.alloc.init;
      a.setObjectForKey(font(r, size), $.NSFontAttributeName);
      const p = $.NSMutableParagraphStyle.alloc.init;
      p.setAlignment(plan.align[r.align] || 0);
      a.setObjectForKey(p, $.NSParagraphStyleAttributeName);
      if (pass === 'under') {
        const c = r.stroke && r.stroke_width ? rgba(r.stroke) : rgba(r.color);
        a.setObjectForKey(c, $.NSForegroundColorAttributeName);
        if (r.stroke && r.stroke_width) {
          a.setObjectForKey(c, $.NSStrokeColorAttributeName);
          a.setObjectForKey($(-200 * r.stroke_width / r.size), $.NSStrokeWidthAttributeName);
        }
        if (r.shadow) {
          const s = $.NSShadow.alloc.init, o = r.shadow_offset.split(/\s+/).map(Number), t = o[1] * Math.PI / 180;
          s.setShadowColor(rgba(r.shadow)); s.setShadowBlurRadius(r.shadow_blur * k);
          s.setShadowOffset($.NSMakeSize(o[0] * k * Math.cos(t), o[0] * k * Math.sin(t)));
          a.setObjectForKey(s, $.NSShadowAttributeName);
        }
      } else a.setObjectForKey(rgba(r.color), $.NSForegroundColorAttributeName);
      out.appendAttributedString(styled(r.text, a));
    }
    return out;
  }
  for (const tile of plan.tiles) {
    ctx.saveGraphicsState;
    const box = $.NSMakeRect(tile.x, tile.y, tile.w, tile.h);
    $.NSColor.blackColor.setFill; $.NSRectFill(box); $.NSBezierPath.clipRect(box);
    const k = tile.h / plan.canvas[1];
    for (const it of tile.items) {
      ctx.saveGraphicsState;
      const m = $.NSAffineTransform.transform;
      m.translateXByYBy(tile.x + tile.w / 2 + it.x * k, tile.y + tile.h / 2 + it.y * k);
      m.rotateByDegrees(it.rotation); m.concat;
      if (it.kind === 'image') {
        const img = image(it.picture);
        if (!img.isNil()) {
          const s = img.size, c = it.crop, w = it.w * k, h = it.h * k;
          img.drawInRectFromRectOperationFraction($.NSMakeRect(-w / 2, -h / 2, w, h),
            $.NSMakeRect(c[0] * s.width, (1 - c[3]) * s.height, (c[2] - c[0]) * s.width, (c[3] - c[1]) * s.height), $.NSCompositingOperationSourceOver, it.opacity);
        }
      } else if (it.runs.length) {
        const q = k * it.scale * plan.canvas[1] / 1080, cg = ctx.CGContext;
        $.CGContextSetAlpha(cg, it.opacity);
        for (const pass of ['under', 'over']) {
          const s = string(it.runs, q, pass), z = s.size, first = font(it.runs[0], it.runs[0].size * q);
          s.drawInRect($.NSMakeRect(-z.width / 2 - 2, first.ascender - first.capHeight / 2 - z.height, z.width + 4, z.height));
        }
      }
      ctx.restoreGraphicsState;
    }
    ctx.restoreGraphicsState;
    if (tile.label) {
      const a = $.NSMutableDictionary.alloc.init;
      a.setObjectForKey($.NSFont.boldSystemFontOfSize(plan.label * 0.62), $.NSFontAttributeName);
      a.setObjectForKey($.NSColor.whiteColor, $.NSForegroundColorAttributeName);
      styled(tile.label, a).drawAtPoint($.NSMakePoint(tile.x + 4, tile.y - plan.label + 3));
    }
  }
  ctx.flushGraphics;
  const png = argv[1].toLowerCase().endsWith('.png');
  const data = rep.representationUsingTypeProperties(png ? $.NSBitmapImageFileTypePNG : $.NSBitmapImageFileTypeJPEG, png ? $() : $({NSImageCompressionFactor: 0.85}));
  if (!data.writeToFileAtomically(argv[1], true)) throw new Error('could not write ' + argv[1]);
  return JSON.stringify(Object.keys(missing));
}
"""


def _extract(job: tuple[str, float, tuple[str, ...], int, Path]) -> str | None:
    """Save one source frame; returns a problem or None."""
    file, at, filters, width, out = job
    # Effects first: their sizes are in pixels of the full frame, not of the small tile.
    chain = ",".join([*filters, f"scale='min({width},iw)':-2"])
    still = Path(file).suffix.lower() in STILLS
    for seek in ([None] if still else [at, max(0.0, at - 0.2)]):
        cmd = ["ffmpeg", "-v", "error", "-y", *([] if seek is None else ["-ss", f"{seek:.3f}"]), "-i", file, "-frames:v", "1", "-vf", chain, "-pix_fmt", "rgba", str(out)]
        run = subprocess.run(cmd, capture_output=True, text=True, errors="replace", check=False)
        if run.returncode == 0 and out.is_file():
            return None
    return f"{Path(file).name}: {'file not found' if not Path(file).is_file() else run.stderr.strip()[:120] or 'no frame at this time'}"


def render_sheet(doc: FCPDocument, times: list[float], out: str | Path, *, columns: int | None = None, tile_width: int | None = None) -> dict[str, Any]:
    """Draw the timeline at ``times`` as one picture with a time under every tile."""
    scenes = [scene(doc, t) for t in times]
    res = _draw([{"label": f"{t:g}s", "items": s["items"]} for t, s in zip(times, scenes)], doc.canvas_size, out, columns, tile_width)
    res["tiles"] = [{"tile": i + 1, "at": t} for i, t in enumerate(times)]
    if not_drawn := list(dict.fromkeys(n for s in scenes for n in s["not_drawn"])):
        res["effects_not_drawn"] = not_drawn
    return res


def footage_sheet(
    shots: list[tuple[MediaInfo, float]],
    out: str | Path,
    *,
    region: tuple[float, float, float, float] | None = None,
    columns: int | None = None,
) -> dict[str, Any]:
    """Draw frames of source files, by each file's own time, before any of them is in a project."""
    crop = list(region or (0.0, 0.0, 1.0, 1.0))
    sizes = []
    for info, _ in shots:
        if not (info.has_video and info.width and info.height):
            raise FcpCliError(f"{Path(info.path).name} has no picture", hint="For sound, use: fcp-cli media transcribe, or media beats for a song")
        sizes.append((info.width * (crop[2] - crop[0]), info.height * (crop[3] - crop[1])))
    one = len({s for s in sizes}) == 1
    cw, ch = (1920, max(1, round(1920 * sizes[0][1] / sizes[0][0]))) if one else (1920, 1080)
    files = {info.path for info, _ in shots}
    tiles = []
    for (info, t), (w, h) in zip(shots, sizes):
        fit = min(cw / w, ch / h)
        item = {
            "kind": "image", "name": info.name, "file": info.path, "source_time": t, "x": 0.0, "y": 0.0, "w": w * fit, "h": h * fit,
            "crop": crop, "rotation": 0.0, "opacity": 1.0, "filters": [],
        }
        tiles.append({"label": f"{t:g}s" if len(files) == 1 else f"{Path(info.path).name}  {t:g}s", "items": [item]})
    res = _draw(tiles, (cw, ch), out, columns, None)
    res["tiles"] = [{"tile": i + 1, "file": Path(info.path).name, "at": t} for i, (info, t) in enumerate(shots)]
    return res


def _draw(scenes: list[dict[str, Any]], canvas: tuple[int, int], out: str | Path, columns: int | None, tile_width: int | None) -> dict[str, Any]:
    for tool in ("ffmpeg", "osascript"):
        if shutil.which(tool) is None:
            raise ToolError(f"{tool} is required for previews", code="missing_tool", hint="Install it with: brew install ffmpeg" if tool == "ffmpeg" else "Previews need macOS")
    target = Path(out).expanduser().resolve()
    if target.suffix.lower() not in (".png", ".jpg", ".jpeg"):
        raise FcpCliError(f"A preview is a .jpg or .png file, not {target.suffix or 'a file without an extension'}")
    cw, ch = canvas
    upright = ch > cw
    columns = min(columns or (7 if upright else 4), len(scenes))
    rows = math.ceil(len(scenes) / columns)
    gap, label = 6, 26
    tw = tile_width or max(120, min(480, round(480 * cw / ch), (2000 - gap) // columns - gap))
    th = round(tw * ch / cw)
    width, height = columns * (tw + gap) + gap, rows * (th + label + gap) + gap
    problems: list[str] = []
    with tempfile.TemporaryDirectory() as raw:
        tmp = Path(raw)
        jobs: dict[tuple[Any, ...], Path] = {}
        tiles = []
        for i, s in enumerate(scenes):
            for it in s["items"]:
                if it["kind"] == "image":
                    # Zoomed-in pictures need more detail than the tile is wide.
                    shown = it["w"] / max(0.05, it["crop"][2] - it["crop"][0]) * tw / cw
                    key = (it["file"], it["source_time"], tuple(it["filters"]), int(min(3840, max(320, math.ceil(shown / 320) * 320))))
                    it["picture"] = str(jobs.setdefault(key, tmp / f"{len(jobs)}.png"))
            col, row = i % columns, i // columns
            tiles.append({"x": gap + col * (tw + gap), "y": height - (row + 1) * (th + label + gap) + label, "w": tw, "h": th, "label": f"{i + 1}   {s['label']}", "items": s["items"]})
        # A few decoders at a time: each one already uses several cores.
        with ThreadPoolExecutor(4) as pool:
            for problem in pool.map(_extract, [(*key, path) for key, path in jobs.items()]):
                if problem and problem not in problems:
                    problems.append(problem)
        # macOS numbers these differently on Apple silicon, and scripts see the Intel values.
        align = {"center": 1, "right": 2} if platform.machine() == "arm64" else {"center": 2, "right": 1}
        plan, script = tmp / "plan.json", tmp / "draw.js"
        plan.write_text(json.dumps({"width": width, "height": height, "canvas": [cw, ch], "label": label, "align": align, "tiles": tiles}), encoding="utf-8")
        script.write_text(_DRAW, encoding="utf-8")
        target.parent.mkdir(parents=True, exist_ok=True)
        run = subprocess.run(["osascript", "-l", "JavaScript", str(script), str(plan), str(target)], capture_output=True, text=True, check=False)
        if run.returncode != 0:
            raise ToolError(f"Could not draw the preview: {run.stderr.strip()[-300:]}")
        fonts = json.loads(run.stdout.strip() or "[]")
    res: dict[str, Any] = {"file": str(target), "size": f"{width}x{height}"}
    if fonts:
        res["fonts_not_installed"] = fonts
    if problems:
        res["problems"] = problems[:10]
    return res

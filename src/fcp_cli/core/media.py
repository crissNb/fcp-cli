"""Media inspection, silence detection, loudness analysis, and peak detection via ffprobe/ffmpeg."""

from __future__ import annotations

from dataclasses import dataclass, asdict
from fractions import Fraction
import json
from pathlib import Path
import re
import shutil
import subprocess
import unicodedata

from fcp_cli import profiles
from fcp_cli.core.errors import NotFoundError, suggest
from fcp_cli.core.timecode import RationalTime

MEDIA_EXTENSIONS = {
    ".png", ".jpg", ".jpeg", ".webp", ".tif", ".tiff", ".heic", ".heif", ".bmp", ".gif",
    ".mov", ".mp4", ".m4v", ".webm", ".mkv", ".mp3", ".wav", ".m4a", ".aif", ".aiff", ".caf", ".flac", ".aac",
}
STILL_EXTENSIONS = {".png", ".jpg", ".jpeg", ".webp", ".tif", ".tiff", ".heic", ".heif", ".bmp"}


@dataclass
class MediaInfo:
    path: str
    uri: str
    name: str
    media_kind: str  # "video_audio" | "video_only" | "audio_only" | "still"
    duration: RationalTime
    width: int | None = None
    height: int | None = None
    frame_duration: RationalTime | None = None
    fps: float | None = None
    video_codec: str | None = None
    audio_codec: str | None = None
    audio_channels: int | None = None
    audio_sample_rate: int | None = None
    audio_streams: int = 0
    video_streams: int = 0
    color_space: str | None = None

    @property
    def has_video(self) -> bool:
        return self.media_kind in ("video_audio", "video_only", "still")

    @property
    def has_audio(self) -> bool:
        return self.media_kind in ("video_audio", "audio_only")

    @property
    def is_still(self) -> bool:
        return self.media_kind == "still"

    def to_dict(self) -> dict:
        d = asdict(self)
        d["duration"] = self.duration.to_fcpxml()
        d["duration_seconds"] = round(self.duration.to_seconds(), 4)
        d["frame_duration"] = self.frame_duration.to_fcpxml() if self.frame_duration else None
        return d


def path_to_uri(path: str | Path) -> str:
    """Return a properly percent-encoded ``file://`` URI."""
    return Path(path).expanduser().resolve().as_uri()


def _parse_fps(rate_str: str | None) -> tuple[Fraction | None, float | None]:
    if not rate_str or rate_str in ("0/0", "N/A"):
        return None, None
    try:
        if "/" in rate_str:
            n, d = rate_str.split("/", 1)
            ni, di = int(n), int(d)
            if ni <= 0 or di <= 0:
                return None, None
            fps_frac = Fraction(ni, di)
        else:
            val = float(rate_str)
            if val <= 0:
                return None, None
            fps_frac = Fraction(str(val)).limit_denominator(100000)
        return fps_frac, float(fps_frac)
    except (ValueError, ZeroDivisionError):
        return None, None


def _normalize_frame_duration(fps_frac: Fraction) -> RationalTime:
    """Snap common NTSC/integer framerates to Apple's canonical frameDuration."""
    val = float(fps_frac)
    canonical = (
        (23.976, Fraction(1001, 24000)),
        (24.0, Fraction(100, 2400)),
        (25.0, Fraction(100, 2500)),
        (29.97, Fraction(1001, 30000)),
        (30.0, Fraction(100, 3000)),
        (50.0, Fraction(100, 5000)),
        (59.94, Fraction(1001, 60000)),
        (60.0, Fraction(100, 6000)),
    )
    for target, fd in canonical:
        if abs(val - target) < 0.05:
            return RationalTime(fd)
    return RationalTime(Fraction(1, 1) / fps_frac)


def media_files() -> list[Path]:
    """Everything in the profile's ``media_dirs``, in the order of the folders."""
    out: list[Path] = []
    for folder in profiles.active().asset_dirs("media_dirs"):
        if folder.is_dir():
            out += sorted(f for f in folder.resolve().rglob("*") if f.suffix.lower() in MEDIA_EXTENSIONS and not f.name.startswith(".") and f.is_file())
    return out


def _fold(name: str) -> str:
    return unicodedata.normalize("NFC", name).lower()


def named_media(name: str) -> Path | None:
    """The file with this name, with or without its ending, in the profile's media folders."""
    if len(Path(name).parts) != 1:
        return None
    files = media_files()
    exact = (f for f in files if _fold(f.name) == _fold(name))
    return next(exact, None) or next((f for f in files if _fold(f.stem) == _fold(name)), None)


def locate_media(raw: str | Path) -> Path:
    """The file at this path or, for a plain name, in the profile's media folders."""
    p = Path(raw).expanduser()
    if p.is_file():
        return p.resolve()
    if hit := named_media(str(raw)):
        return hit
    near = suggest(p.name, {f.name for f in media_files()}) if len(p.parts) == 1 else []
    raise NotFoundError(
        f"Media file not found: {raw}",
        code="file_not_found",
        hint=f"Did you mean {', '.join(near)}?" if near else "Check the path, or list the files in the profile's own folders with: fcp-cli media find",
    )


def probe_media(path: str | Path) -> MediaInfo:
    """Inspect a local video, audio, or still image file with ``ffprobe``."""
    p = locate_media(path)
    ffprobe = shutil.which("ffprobe")
    if ffprobe is None:
        raise RuntimeError("ffprobe is required on PATH to probe media files")

    proc = subprocess.run(
        [
            ffprobe,
            "-v",
            "error",
            "-print_format",
            "json",
            "-show_format",
            "-show_streams",
            str(p),
        ],
        capture_output=True,
        text=True,
        check=False,
    )
    if proc.returncode != 0:
        raise RuntimeError(f"ffprobe failed for {p}: {proc.stderr.strip()}")

    data = json.loads(proc.stdout)
    streams = data.get("streams", [])
    fmt = data.get("format", {})

    v_streams = [s for s in streams if s.get("codec_type") == "video" and s.get("disposition", {}).get("attached_pic", 0) == 0]
    a_streams = [s for s in streams if s.get("codec_type") == "audio"]

    ext = p.suffix.lower()
    is_still = ext in STILL_EXTENSIONS or (
        len(v_streams) == 1
        and len(a_streams) == 0
        and v_streams[0].get("codec_name") in ("png", "mjpeg", "webp", "bmp", "tiff")
        and fmt.get("duration") is None
    )

    dur_raw = fmt.get("duration")
    if is_still or dur_raw is None:
        duration = RationalTime.zero()
    else:
        duration = RationalTime.from_seconds(float(dur_raw))

    width = height = None
    frame_duration = None
    fps_val = None
    v_codec = None
    color_space = None

    if v_streams:
        vs = v_streams[0]
        width = int(vs["width"]) if vs.get("width") is not None else None
        height = int(vs["height"]) if vs.get("height") is not None else None
        v_codec = vs.get("codec_name")
        if not is_still:
            fps_frac, fps_val = _parse_fps(vs.get("avg_frame_rate"))
            if fps_frac is None:
                fps_frac, fps_val = _parse_fps(vs.get("r_frame_rate"))
            if fps_frac is not None:
                frame_duration = _normalize_frame_duration(fps_frac)
        cs = vs.get("color_space", "")
        if "bt2020" in cs:
            color_space = "9-1-9 (Rec. 2020)"
        else:
            color_space = "1-1-1 (Rec. 709)"

    a_codec = None
    a_channels = None
    a_rate = None
    if a_streams:
        aus = a_streams[0]
        a_codec = aus.get("codec_name")
        a_channels = int(aus["channels"]) if aus.get("channels") is not None else 2
        a_rate = int(aus["sample_rate"]) if aus.get("sample_rate") is not None else 48000

    if is_still:
        kind = "still"
    elif v_streams and a_streams:
        kind = "video_audio"
    elif v_streams:
        kind = "video_only"
    elif a_streams:
        kind = "audio_only"
    else:
        raise ValueError(f"File has no usable video or audio streams: {p}")

    return MediaInfo(
        path=str(p),
        uri=p.as_uri(),
        name=p.stem,
        media_kind=kind,
        duration=duration,
        width=width,
        height=height,
        frame_duration=frame_duration,
        fps=round(fps_val, 3) if fps_val is not None else None,
        video_codec=v_codec,
        audio_codec=a_codec,
        audio_channels=a_channels,
        audio_sample_rate=a_rate,
        audio_streams=len(a_streams),
        video_streams=len(v_streams),
        color_space=color_space,
    )


_SILENCE_START_RE = re.compile(r"silence_start:\s*([0-9.]+)")
_SILENCE_END_RE = re.compile(r"silence_end:\s*([0-9.]+)\s*\|\s*silence_duration:\s*([0-9.]+)")


def detect_silence(
    path: str | Path,
    noise_db: float = -35.0,
    min_duration: float = 0.4,
    start_time: float | None = None,
    duration: float | None = None,
) -> dict:
    """Detect silent intervals and derived speech intervals using ``ffmpeg``."""
    p = Path(path).expanduser().resolve()
    ffmpeg = shutil.which("ffmpeg")
    if ffmpeg is None:
        raise RuntimeError("ffmpeg is required on PATH for silence detection")

    info = probe_media(p)
    total_dur = info.duration.to_seconds()
    cmd = [ffmpeg, "-hide_banner", "-nostats"]
    if start_time is not None and start_time > 0:
        cmd += ["-ss", f"{start_time:.3f}"]
    cmd += ["-i", str(p)]
    if duration is not None and duration > 0:
        cmd += ["-t", f"{duration:.3f}"]
        total_dur = min(total_dur, duration)
    cmd += ["-af", f"silencedetect=noise={noise_db}dB:d={min_duration}", "-f", "null", "-"]

    proc = subprocess.run(cmd, capture_output=True, text=True, check=False)
    offset = start_time or 0.0
    silences: list[dict[str, float]] = []
    cur_start: float | None = None
    for line in proc.stderr.splitlines():
        ms = _SILENCE_START_RE.search(line)
        if ms:
            cur_start = float(ms.group(1))
            continue
        me = _SILENCE_END_RE.search(line)
        if me:
            end_val = float(me.group(1))
            dur_val = float(me.group(2))
            st = cur_start if cur_start is not None else max(0.0, end_val - dur_val)
            silences.append(
                {
                    "start": round(offset + st, 3),
                    "end": round(offset + end_val, 3),
                    "duration": round(dur_val, 3),
                }
            )
            cur_start = None
    if cur_start is not None and cur_start < total_dur:
        silences.append(
            {
                "start": round(offset + cur_start, 3),
                "end": round(offset + total_dur, 3),
                "duration": round(total_dur - cur_start, 3),
            }
        )

    speech: list[dict[str, float]] = []
    cursor = offset
    end_limit = offset + total_dur
    for s in silences:
        if s["start"] > cursor + 0.02:
            speech.append(
                {
                    "start": round(cursor, 3),
                    "end": round(s["start"], 3),
                    "duration": round(s["start"] - cursor, 3),
                }
            )
        cursor = max(cursor, s["end"])
    if cursor < end_limit - 0.02:
        speech.append(
            {
                "start": round(cursor, 3),
                "end": round(end_limit, 3),
                "duration": round(end_limit - cursor, 3),
            }
        )

    return {
        "file": str(p),
        "noise_db": noise_db,
        "min_duration": min_duration,
        "analyzed_range": [round(offset, 3), round(end_limit, 3)],
        "silences": silences,
        "speech": speech,
    }


def analyze_loudness(path: str | Path, duration: float | None = None, start: float = 0.0) -> dict:
    """Measure integrated loudness (LUFS), loudness range (LRA), and true peak via EBU R128."""
    p = Path(path).expanduser().resolve()
    ffmpeg = shutil.which("ffmpeg")
    if ffmpeg is None:
        raise RuntimeError("ffmpeg is required on PATH for loudness analysis")

    cmd = [ffmpeg, "-hide_banner", "-nostats"]
    if start > 0:
        cmd += ["-ss", f"{start:.3f}"]
    cmd += ["-i", str(p)]
    if duration is not None and duration > 0:
        cmd += ["-t", f"{duration:.3f}"]
    cmd += ["-vn", "-af", "ebur128=peak=true:framelog=quiet", "-f", "null", "-"]
    proc = subprocess.run(cmd, capture_output=True, text=True, check=False)
    text = proc.stderr

    def _grab(pattern: str) -> float | None:
        m = re.search(pattern, text)
        return float(m.group(1)) if m else None

    return {
        "file": str(p),
        "integrated_lufs": _grab(r"I:\s*(-?[0-9.]+)\s*LUFS"),
        "loudness_range_lu": _grab(r"LRA:\s*(-?[0-9.]+)\s*LU"),
        "true_peak_dbtp": _grab(r"Peak:\s*(-?[0-9.]+)\s*dBFS"),
    }


def detect_peaks(
    path: str | Path,
    threshold_db: float = -12.0,
    min_gap: float = 0.35,
    max_duration: float = 120.0,
) -> dict:
    """Extract high-energy audio transient/beat timestamps using ffmpeg astats."""
    p = Path(path).expanduser().resolve()
    ffmpeg = shutil.which("ffmpeg")
    if ffmpeg is None:
        raise RuntimeError("ffmpeg is required on PATH for peak detection")

    cmd = [
        ffmpeg,
        "-hide_banner",
        "-nostats",
        "-i",
        str(p),
        "-t",
        f"{max_duration:.3f}",
        "-af",
        "asetnsamples=n=4800:p=1,astats=metadata=1:reset=1,ametadata=print:key=lavfi.astats.Overall.RMS_level",
        "-f",
        "null",
        "-",
    ]
    proc = subprocess.run(cmd, capture_output=True, text=True, check=False)

    cur_time: float | None = None
    peaks: list[dict[str, float]] = []
    last_peak_t = -min_gap
    for line in proc.stderr.splitlines():
        mt = re.search(r"pts_time:([0-9.]+)", line)
        if mt:
            cur_time = float(mt.group(1))
            continue
        mr = re.search(r"RMS_level=(-?[0-9.]+|-inf)", line)
        if mr and cur_time is not None:
            val_str = mr.group(1)
            if val_str == "-inf":
                continue
            rms = float(val_str)
            if rms >= threshold_db and (cur_time - last_peak_t) >= min_gap:
                peaks.append({"time": round(cur_time, 3), "rms_db": round(rms, 2)})
                last_peak_t = cur_time

    return {
        "file": str(p),
        "threshold_db": threshold_db,
        "min_gap": min_gap,
        "peaks": peaks,
    }

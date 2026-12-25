"""Video format presets, frame-rate mappings, and audio rate helpers."""

from __future__ import annotations

from dataclasses import dataclass
from fractions import Fraction
import re

from fcp_cli.core.timecode import RationalTime

REC709 = "1-1-1 (Rec. 709)"
REC2020 = "9-1-9 (Rec. 2020)"
REC2020_HLG = "9-18-9 (Rec. 2020 HLG)"
SRGB = "sRGB IEC61966-2.1"

ALLOWED_SEQUENCE_AUDIO_RATES = (
    (32000, "32k"),
    (44100, "44.1k"),
    (48000, "48k"),
    (88200, "88.2k"),
    (96000, "96k"),
    (176400, "176.4k"),
    (192000, "192k"),
)

_FRAME_RATE_MAP: dict[str, tuple[RationalTime, str]] = {
    "23.976": (RationalTime(Fraction(1001, 24000)), "2398"),
    "23.98": (RationalTime(Fraction(1001, 24000)), "2398"),
    "24": (RationalTime(Fraction(100, 2400)), "24"),
    "25": (RationalTime(Fraction(100, 2500)), "25"),
    "29.97": (RationalTime(Fraction(1001, 30000)), "2997"),
    "30": (RationalTime(Fraction(100, 3000)), "30"),
    "50": (RationalTime(Fraction(100, 5000)), "50"),
    "59.94": (RationalTime(Fraction(1001, 60000)), "5994"),
    "60": (RationalTime(Fraction(100, 6000)), "60"),
}

_PRESETS: dict[str, tuple[int, int]] = {
    "720p": (1280, 720),
    "1080p": (1920, 1080),
    "hd": (1920, 1080),
    "4k": (3840, 2160),
    "uhd": (3840, 2160),
    "2k": (2560, 1440),
    "1440p": (2560, 1440),
    "shorts": (1080, 1920),
    "reels": (1080, 1920),
    "tiktok": (1080, 1920),
    "vertical": (1080, 1920),
    "vertical-1080p": (1080, 1920),
    "vertical-720p": (720, 1280),
    "vertical-4k": (2160, 3840),
    "square": (1080, 1080),
    "ultrawide": (3440, 1440),
}

_CUSTOM_RES_RE = re.compile(r"^\s*(\d+)\s*[xX]\s*(\d+)\s*$")


@dataclass(frozen=True)
class FormatSpec:
    width: int
    height: int
    frame_duration: RationalTime | None
    fps_label: str
    name: str
    color_space: str = REC709

    @property
    def fps_value(self) -> float:
        if self.frame_duration is None or self.frame_duration.value == 0:
            return 0.0
        return float(Fraction(1, 1) / self.frame_duration.value)

    def to_attrs(self, format_id: str) -> dict[str, str]:
        attrs: dict[str, str] = {
            "id": format_id,
            "name": self.name,
            "width": str(self.width),
            "height": str(self.height),
        }
        if self.frame_duration is not None:
            attrs["frameDuration"] = self.frame_duration.to_fcpxml()
        if self.color_space:
            attrs["colorSpace"] = self.color_space
        return attrs


def canonical_format_name(width: int, height: int, fps_label: str | None) -> str:
    if not fps_label:
        return "FFVideoFormatRateUndefined"
    if (width, height) == (1920, 1080):
        return f"FFVideoFormat1080p{fps_label}"
    if (width, height) == (1280, 720):
        return f"FFVideoFormat720p{fps_label}"
    if (width, height) == (3840, 2160):
        return f"FFVideoFormat3840x2160p{fps_label}"
    return f"FFVideoFormat{width}x{height}p{fps_label}"


def resolve_frame_duration(fps: str | int | float | Fraction) -> tuple[RationalTime, str]:
    """Return ``(frame_duration, fps_label)`` for a requested FPS."""
    if isinstance(fps, Fraction):
        fps_float = float(fps)
    else:
        raw = str(fps).strip()
        if raw in _FRAME_RATE_MAP:
            return _FRAME_RATE_MAP[raw]
        fps_float = float(raw)

    if fps_float <= 0:
        raise ValueError(f"FPS must be positive, got {fps!r}")

    # Match closest standard rate within 0.05 fps
    best_key: str | None = None
    best_diff = 0.05
    for key in _FRAME_RATE_MAP:
        diff = abs(float(key) - fps_float)
        if diff < best_diff:
            best_diff = diff
            best_key = key
    if best_key is not None:
        return _FRAME_RATE_MAP[best_key]

    fd = RationalTime(Fraction(1, 1) / Fraction(str(round(fps_float, 4))).limit_denominator(10000))
    label = str(round(fps_float)).rstrip("0").rstrip(".") or "30"
    return fd, label


def resolve_format(
    preset: str = "1080p",
    fps: str | int | float | None = 30,
    color_space: str = REC709,
) -> FormatSpec:
    """Build a ``FormatSpec`` from a preset name or ``WxH`` string."""
    key = preset.strip().lower()
    if key in _PRESETS:
        w, h = _PRESETS[key]
    else:
        m = _CUSTOM_RES_RE.match(preset)
        if not m:
            known = ", ".join(sorted(_PRESETS))
            raise ValueError(f"Unknown format preset {preset!r}. Use WxH or one of: {known}")
        w, h = int(m.group(1)), int(m.group(2))

    if fps is None:
        return FormatSpec(
            width=w,
            height=h,
            frame_duration=None,
            fps_label="",
            name="FFVideoFormatRateUndefined",
            color_space=color_space,
        )

    fd, fps_label = resolve_frame_duration(fps)
    return FormatSpec(
        width=w,
        height=h,
        frame_duration=fd,
        fps_label=fps_label,
        name=canonical_format_name(w, h, fps_label),
        color_space=color_space,
    )


def format_still_spec(width: int, height: int, color_space: str = REC709) -> FormatSpec:
    return FormatSpec(
        width=width,
        height=height,
        frame_duration=None,
        fps_label="",
        name="FFVideoFormatRateUndefined",
        color_space=color_space,
    )


def sequence_audio_rate(sample_rate_hz: int | str | None) -> str:
    """Convert numeric sample rate (e.g. ``48000``) to FCPXML ``%audioHz`` (``48k``)."""
    if sample_rate_hz is None:
        return "48k"
    raw = str(sample_rate_hz).strip().lower()
    allowed_strs = {label for _, label in ALLOWED_SEQUENCE_AUDIO_RATES}
    if raw in allowed_strs:
        return raw
    try:
        hz = int(round(float(raw.rstrip("hz"))))
    except ValueError:
        return "48k"
    closest = min(ALLOWED_SEQUENCE_AUDIO_RATES, key=lambda pair: abs(pair[0] - hz))
    return closest[1]


def asset_audio_rate(sample_rate_hz: int | str | None) -> str:
    """Format asset ``audioRate`` as integer Hz string (e.g. ``"48000"``)."""
    if sample_rate_hz is None:
        return "48000"
    raw = str(sample_rate_hz).strip().lower()
    for hz, label in ALLOWED_SEQUENCE_AUDIO_RATES:
        if raw == label:
            return str(hz)
    return str(int(round(float(raw.rstrip("hz")))))


def list_presets() -> dict[str, tuple[int, int]]:
    return dict(_PRESETS)

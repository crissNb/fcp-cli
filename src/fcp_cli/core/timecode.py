"""Rational, frame-accurate time representation for FCPXML.

FCPXML stores times as rational fractions of seconds ending in ``s``, such as
``"0s"``, ``"5s"``, or ``"1001/30000s"`` with a 64-bit numerator and 32-bit
denominator. Using ``fractions.Fraction`` eliminates floating-point drift.
"""

from __future__ import annotations

from dataclasses import dataclass
from fractions import Fraction
import math
import re
from typing import Union

MAX_NUM = (1 << 63) - 1
MAX_DEN = (1 << 31) - 1

_RATIONAL_RE = re.compile(r"^\s*([+-]?\d+)\s*/\s*(\d+)\s*s?\s*$")
_FLOAT_SEC_RE = re.compile(r"^\s*([+-]?\d+(?:\.\d+)?(?:[eE][+-]?\d+)?)\s*s?\s*$")
_FRAME_RE = re.compile(r"^\s*([+-]?\d+)\s*f\s*$", re.IGNORECASE)
_TIMECODE_MS_RE = re.compile(
    r"^\s*([+-])?(?:(\d+):)?(\d{1,2}):(\d{1,2}(?:\.\d+)?)\s*$"
)
_TIMECODE_FR_RE = re.compile(
    r"^\s*([+-])?(\d{1,2}):(\d{1,2}):(\d{1,2})[:;](\d{1,3})\s*$"
)

TimeLike = Union["RationalTime", Fraction, int, float, str]


def _clamp_fraction(value: Fraction) -> Fraction:
    """Ensure denominator fits in signed 32-bit and numerator in signed 64-bit."""
    if value.denominator <= MAX_DEN and abs(value.numerator) <= MAX_NUM:
        return value
    return value.limit_denominator(MAX_DEN)


@dataclass(frozen=True, order=True)
class RationalTime:
    """Immutable rational time in seconds."""

    value: Fraction

    def __post_init__(self) -> None:
        frac = self.value if isinstance(self.value, Fraction) else Fraction(self.value)
        object.__setattr__(self, "value", _clamp_fraction(frac))

    @classmethod
    def zero(cls) -> "RationalTime":
        return cls(Fraction(0, 1))

    @classmethod
    def from_seconds(cls, seconds: float | int | Fraction) -> "RationalTime":
        if isinstance(seconds, Fraction):
            return cls(seconds)
        if isinstance(seconds, int):
            return cls(Fraction(seconds, 1))
        if not math.isfinite(seconds):
            raise ValueError(f"Non-finite seconds value: {seconds!r}")
        # Limit denominator to keep FCPXML tidy (e.g. 1/3 -> 1/3, 0.1 -> 1/10)
        return cls(Fraction(str(round(seconds, 9))).limit_denominator(1_000_000))

    @classmethod
    def parse(
        cls,
        raw: TimeLike,
        fps: Fraction | float | int | None = None,
        frame_duration: "RationalTime | None" = None,
    ) -> "RationalTime":
        """Parse FCPXML rationals, seconds, frames (``24f``), or timecodes."""
        if isinstance(raw, RationalTime):
            return raw
        if isinstance(raw, (Fraction, int, float)):
            return cls.from_seconds(raw)
        if not isinstance(raw, str):
            raise TypeError(f"Unsupported time value type: {type(raw).__name__}")

        s = raw.strip()
        if not s:
            raise ValueError("Empty time string")

        eff_fd: Fraction | None = None
        if frame_duration is not None:
            eff_fd = frame_duration.value
        elif fps is not None:
            fps_frac = fps if isinstance(fps, Fraction) else Fraction(str(fps))
            if fps_frac > 0:
                eff_fd = Fraction(1, 1) / fps_frac

        # Rational like "1001/30000s" or "1001/30000"
        m = _RATIONAL_RE.match(s)
        if m:
            num, den = int(m.group(1)), int(m.group(2))
            if den == 0:
                raise ValueError(f"Zero denominator in time string: {raw!r}")
            return cls(Fraction(num, den))

        # Frames like "24f"
        m = _FRAME_RE.match(s)
        if m:
            if eff_fd is None:
                raise ValueError(
                    f"Frame time {raw!r} requires fps or frame_duration context"
                )
            frames = int(m.group(1))
            return cls(frames * eff_fd)

        # Timecode with frames HH:MM:SS:FF or HH:MM:SS;FF
        m = _TIMECODE_FR_RE.match(s)
        if m:
            sign = -1 if m.group(1) == "-" else 1
            hh, mm, ss, ff = int(m.group(2)), int(m.group(3)), int(m.group(4)), int(m.group(5))
            if eff_fd is None:
                raise ValueError(
                    f"Frame timecode {raw!r} requires fps or frame_duration context"
                )
            total_sec = Fraction(hh * 3600 + mm * 60 + ss, 1) + ff * eff_fd
            return cls(sign * total_sec)

        # Timecode with optional fractional seconds MM:SS.mmm or HH:MM:SS.mmm
        m = _TIMECODE_MS_RE.match(s)
        if m:
            sign = -1 if m.group(1) == "-" else 1
            hh = int(m.group(2)) if m.group(2) is not None else 0
            mm = int(m.group(3))
            ss = Fraction(m.group(4))
            total = Fraction(hh * 3600 + mm * 60, 1) + ss
            return cls(sign * total)

        # Seconds like "5s", "12.5s", "3.25"
        m = _FLOAT_SEC_RE.match(s)
        if m:
            return cls(Fraction(m.group(1)).limit_denominator(1_000_000))

        # Suffixes like "500ms" or "2m"
        lower = s.lower()
        if lower.endswith("ms"):
            ms = Fraction(lower[:-2].strip())
            return cls((ms / 1000).limit_denominator(1_000_000))
        if lower.endswith("m") and not lower.endswith("ms"):
            mins = Fraction(lower[:-1].strip())
            return cls((mins * 60).limit_denominator(1_000_000))

        raise ValueError(f"Cannot parse time value: {raw!r}")

    def snap_to_frame(self, frame_duration: "RationalTime") -> "RationalTime":
        """Snap to the nearest exact multiple of ``frame_duration``."""
        fd = frame_duration.value
        if fd <= 0:
            return self
        ratio = self.value / fd
        # Half-to-even rounding via Python round(Fraction)
        frames = round(ratio)
        return RationalTime(frames * fd)

    def ceil_to_frame(self, frame_duration: "RationalTime") -> "RationalTime":
        fd = frame_duration.value
        if fd <= 0:
            return self
        frames = math.ceil(self.value / fd)
        return RationalTime(frames * fd)

    def floor_to_frame(self, frame_duration: "RationalTime") -> "RationalTime":
        fd = frame_duration.value
        if fd <= 0:
            return self
        frames = math.floor(self.value / fd)
        return RationalTime(frames * fd)

    def to_fcpxml(self) -> str:
        """Format as canonical FCPXML rational time string (e.g. ``5s``, ``1001/30000s``)."""
        f = _clamp_fraction(self.value)
        if f.numerator == 0:
            return "0s"
        if f.denominator == 1:
            return f"{f.numerator}s"
        return f"{f.numerator}/{f.denominator}s"

    def to_seconds(self) -> float:
        return float(self.value)

    def to_frames(self, frame_duration: "RationalTime") -> int:
        if frame_duration.value <= 0:
            return 0
        return round(self.value / frame_duration.value)

    def to_timecode(self, fps: float | int | Fraction = 30) -> str:
        """Format as non-drop timecode ``HH:MM:SS:FF``."""
        neg = self.value < 0
        total = abs(self.value)
        fps_int = max(1, round(float(fps)))
        total_frames = round(float(total) * fps_int)
        ff = total_frames % fps_int
        rem = total_frames // fps_int
        ss = rem % 60
        rem //= 60
        mm = rem % 60
        hh = rem // 60
        prefix = "-" if neg else ""
        return f"{prefix}{hh:02d}:{mm:02d}:{ss:02d}:{ff:02d}"

    def is_positive(self) -> bool:
        return self.value > 0

    def __add__(self, other: "RationalTime") -> "RationalTime":
        return RationalTime(self.value + other.value)

    def __sub__(self, other: "RationalTime") -> "RationalTime":
        return RationalTime(self.value - other.value)

    def __mul__(self, factor: Fraction | int | float) -> "RationalTime":
        if isinstance(factor, float):
            factor = Fraction(str(factor)).limit_denominator(1_000_000)
        return RationalTime(self.value * factor)

    def __truediv__(self, divisor: "RationalTime | Fraction | int | float") -> "RationalTime | Fraction":
        if isinstance(divisor, RationalTime):
            return self.value / divisor.value
        if isinstance(divisor, float):
            divisor = Fraction(str(divisor)).limit_denominator(1_000_000)
        return RationalTime(self.value / divisor)

    def __neg__(self) -> "RationalTime":
        return RationalTime(-self.value)

    def __abs__(self) -> "RationalTime":
        return RationalTime(abs(self.value))

    def __str__(self) -> str:
        return self.to_fcpxml()


def parse_time(
    raw: TimeLike,
    fps: Fraction | float | int | None = None,
    frame_duration: RationalTime | None = None,
) -> RationalTime:
    return RationalTime.parse(raw, fps=fps, frame_duration=frame_duration)


def format_fcpxml_time(raw: TimeLike) -> str:
    return RationalTime.parse(raw).to_fcpxml()

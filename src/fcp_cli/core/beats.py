"""Beat, tempo, and drop detection from a music file, using only ffmpeg and the stdlib.

ffmpeg reduces the track to two loudness envelopes (bass and full range) at
``RATE`` samples per second. Rises in those envelopes are the onsets; their
autocorrelation gives the tempo, and the best-aligned phase gives the beat grid.
"""

from __future__ import annotations

from array import array
import math
from pathlib import Path
import shutil
import subprocess
from typing import Any

from fcp_cli.core.errors import NotFoundError, ToolError

RATE = 200  # envelope samples per second: 5 ms, well under one video frame
MIN_BPM, MAX_BPM = 70.0, 180.0


def _envelopes(path: Path, start: float, duration: float) -> tuple[array, array]:
    ffmpeg = shutil.which("ffmpeg")
    if ffmpeg is None:
        raise ToolError("ffmpeg is required for beat detection", code="missing_tool", hint="Install it with: brew install ffmpeg")
    # Two small processes instead of one joined graph: channel-merge filters behave
    # differently between ffmpeg versions.
    def launch(band: str) -> subprocess.Popen[bytes]:
        chain = (
            f"aformat=channel_layouts=mono,aresample=11025,{band},"
            f"aeval=abs(val(0)):c=same,lowpass=f=30,aresample={RATE}"
        )
        cmd = [ffmpeg, "-v", "error", "-ss", f"{start:.3f}", "-t", f"{duration:.3f}", "-i", str(path),
               "-map", "0:a:0", "-af", chain, "-f", "f32le", "-"]
        return subprocess.Popen(cmd, stdout=subprocess.PIPE, stderr=subprocess.PIPE)

    procs = [launch("lowpass=f=150"), launch("highpass=f=200")]
    bands: list[array] = []
    for proc in procs:
        out, err = proc.communicate()
        if proc.returncode != 0 or not out:
            raise ToolError(f"Could not read audio from {path.name}: {err.decode('utf-8', 'replace').strip()[:300]}")
        data = array("f")
        data.frombytes(out[: len(out) // 4 * 4])
        bands.append(data)
    return bands[0], bands[1]


def _novelty(env: array) -> list[float]:
    """How sharply loudness rises over 20 ms, ignoring steady sound and near-silence."""
    peak = max(env, default=0.0) or 1.0
    floor = peak * 0.01
    logs = [math.log(max(v, floor)) for v in env]
    lag = max(1, RATE // 50)
    return [0.0] * lag + [max(0.0, logs[i] - logs[i - lag]) for i in range(lag, len(logs))]


def _grid_score(nov: list[float], period: float, phase: float) -> float:
    total, n, t = 0.0, 0, phase
    while t < len(nov) - 1:
        i = int(t)
        total += max(nov[max(0, i - 1): i + 3], default=0.0)
        n += 1
        t += period
    return total / n if n else 0.0


def detect_beats(path: str | Path, *, start: float = 0.0, max_duration: float = 180.0) -> dict[str, Any]:
    """Return tempo, beat times, likely bar starts, loud onsets, and energy drops.

    Times are seconds from the beginning of the file.
    """
    p = Path(path).expanduser().resolve()
    if not p.is_file():
        raise NotFoundError(f"Audio file not found: {p}", code="file_not_found")
    lo, hi = _envelopes(p, start, max_duration)
    n = min(len(lo), len(hi))
    if n < RATE * 2:
        raise ToolError("Need at least 2 seconds of audio to find a beat", code="audio_too_short")
    nov_lo, nov_hi = _novelty(lo[:n]), _novelty(hi[:n])
    nov = [a * 1.5 + b for a, b in zip(nov_lo, nov_hi)]

    # Tempo: strongest self-similarity, with a mild preference for 120 BPM so that
    # half and double tempo do not win on equal evidence.
    mean = sum(nov) / n
    flat = [v - mean for v in nov]
    span = min(n, RATE * 90)
    best_lag, best = 0, -math.inf
    for lag in range(int(RATE * 60 / MAX_BPM), int(RATE * 60 / MIN_BPM) + 1):
        corr = sum(flat[i] * flat[i + lag] for i in range(0, span - lag)) / (span - lag)
        score = corr * math.exp(-0.5 * (math.log2(RATE * 60 / lag / 120.0) / 0.9) ** 2)
        if score > best:
            best, best_lag = score, lag

    # Refine period and phase together against the whole track.
    fit = (-1.0, float(best_lag), 0.0)
    for step in range(-10, 11):
        period = best_lag + step * 0.1
        for phase in range(0, best_lag, 2):
            s = _grid_score(nov, period, phase)
            if s > fit[0]:
                fit = (s, period, float(phase))
    _, period, phase = fit
    beats_i: list[float] = []
    t = phase
    while t < n:
        # Follow small timing changes by snapping to a clear onset within 40 ms.
        a, b = max(0, int(t) - RATE // 25), min(n, int(t) + RATE // 25 + 1)
        j = max(range(a, b), key=nov.__getitem__, default=int(t))
        at = float(j) if b > a and nov[j] > mean * 4 else t
        beats_i.append(at)
        t += period + (at - t) * 0.1

    def secs(i: float) -> float:
        # The rise is measured over 20 ms, so the hit itself starts a little earlier.
        return round(start + max(0.0, i / RATE - 0.01), 3)

    def bass(i: float) -> float:
        a = int(i)
        return max(nov_lo[max(0, a - 3): a + 4], default=0.0)

    bar = max(range(4), key=lambda k: sum(bass(b) for b in beats_i[k::4])) if len(beats_i) >= 8 else 0

    # Drops: where the next two bars are much louder than the two before.
    energy = [a * a * 2 + b * b for a, b in zip(lo, hi)]
    acc = [0.0]
    for v in energy:
        acc.append(acc[-1] + v)
    win = int(period * 8)
    drops: list[dict[str, float]] = []
    for b in beats_i[bar::4]:
        i = int(b)
        if i - win // 2 < 0 or i + win // 2 > n:
            continue
        a0 = max(0, i - win)
        before = (acc[i] - acc[a0]) / max(1, i - a0)
        end = min(n, i + win)
        after = (acc[end] - acc[i]) / max(1, end - i)
        ratio = after / (before + 1e-9)
        if ratio > 1.8:
            drops.append({"time": secs(b), "lift_db": round(10 * math.log10(ratio), 1)})
    drops.sort(key=lambda d: -d["lift_db"])
    spaced: list[dict[str, float]] = []
    for d in drops:
        if all(abs(d["time"] - o["time"]) > win / RATE for o in spaced):
            spaced.append(d)

    thresh = sorted(nov)[int(n * 0.97)]
    onsets: list[float] = []
    for i in range(2, n - 2):
        if nov[i] > thresh and nov[i] == max(nov[i - 2: i + 3]) and (not onsets or secs(i) - onsets[-1] > 0.09):
            onsets.append(secs(i))
    clarity = fit[0] / (mean + 1e-9)
    return {
        "file": str(p),
        "bpm": round(60 * RATE / period, 2),
        "beat_interval": round(period / RATE, 4),
        "confidence": "high" if clarity > 6 else "medium" if clarity > 3 else "low",
        "beats": [secs(b) for b in beats_i],
        "downbeats": [secs(b) for b in beats_i[bar::4]],
        "drops": sorted(spaced[:4], key=lambda d: d["time"]),
        "onsets": onsets,
    }

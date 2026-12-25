"""Word-level transcripts from whisper.cpp, with edges snapped to real silences.

Whisper's own word times run back to back and drift across pauses, which would
chop words when used for cutting. Its alignment points sit inside each word on the
right side of every pause, so edges are rebuilt from those points and from the
silences measured in the recording.
"""

from __future__ import annotations

import json
import os
from pathlib import Path
import shutil
import subprocess
import tempfile
from typing import Any

from fcp_cli.core.errors import NotFoundError, ToolError

MODEL_DIRS = (Path.home() / ".cache" / "whisper.cpp", Path("/opt/homebrew/share/whisper-cpp"), Path("/usr/local/share/whisper-cpp"))
# Better models first; accuracy matters more than speed because beats are found by their words.
MODEL_ORDER = ("large-v3-turbo", "large-v3", "large-v2", "medium", "small", "base", "tiny")
# An alignment point lands about this long after a word begins: median over the 105
# pauses of a 6-minute voiceover (0.08 to 0.30 for the middle 80%).
ONSET_LEAD = 0.13


def find_model(name: str | None = None) -> Path:
    """Model file from ``name`` (a path or part of a file name), the environment, or the best installed."""
    wanted = name or os.environ.get("FCP_CLI_WHISPER_MODEL")
    if wanted and Path(wanted).expanduser().is_file():
        return Path(wanted).expanduser()
    have = [p for d in MODEL_DIRS if d.is_dir() for p in sorted(d.glob("ggml-*.bin")) if "silero" not in p.name]
    if wanted:
        have = [p for p in have if wanted in p.name]
    for size in MODEL_ORDER:
        for p in have:
            if size in p.name:
                return p
    raise NotFoundError(
        f"No speech model found{f' matching {wanted!r}' if wanted else ''}",
        code="missing_model",
        hint=f"Download one from https://huggingface.co/ggerganov/whisper.cpp into {MODEL_DIRS[0]}, for example ggml-large-v3-turbo-q5_0.bin",
    )


def _dtw_preset(model: Path) -> str | None:
    """Name whisper.cpp uses for this model's alignment data."""
    for size in MODEL_ORDER:
        if size in model.name:
            english = ".en" if f"{size}.en" in model.name else ""
            return size.replace("-", ".") + english
    return None


def words_from_tokens(tokens: list[dict[str, Any]], silences: list[tuple[float, float]]) -> list[dict[str, Any]]:
    """Join tokens into words and work out where each begins and ends."""
    raw: list[dict[str, Any]] = []
    for t in tokens:
        text = t["text"]
        if not text.strip() or text.startswith("[_"):
            continue
        begin, end = t["offsets"]["from"] / 1000, t["offsets"]["to"] / 1000
        if text[0] == " " or not raw:
            point = t.get("t_dtw", -1)
            raw.append({"word": text.strip(), "from": begin, "to": end, "point": point / 100 if point >= 0 else None})
        else:
            raw[-1]["word"] += text.strip()
            raw[-1]["to"] = max(raw[-1]["to"], end)
    if not raw:
        return []
    if any(w["point"] is None for w in raw):
        return [{"word": w["word"], "start": round(w["from"], 3), "end": round(max(w["to"], w["from"] + 0.02), 3)} for w in raw]

    starts, ends = [0.0] * len(raw), [0.0] * len(raw)
    first = raw[0]["point"]
    before = [b for _, b in silences if b <= first]
    starts[0] = before[-1] if before and first - before[-1] < 1.0 else max(0.0, first - ONSET_LEAD)
    for i, (a, b) in enumerate(zip(raw, raw[1:])):
        pauses = [(s, e) for s, e in silences if s >= a["point"] - 0.05 and e <= b["point"] + 0.05]
        if pauses:
            ends[i], starts[i + 1] = pauses[0][0], pauses[-1][1]
        else:
            edge = b["point"] - min(ONSET_LEAD, max(0.0, b["point"] - a["point"]) / 2)
            ends[i] = starts[i + 1] = edge
    last = raw[-1]["point"]
    after = [s for s, _ in silences if s >= last - 0.05]
    ends[-1] = after[0] if after and after[0] - last < 1.5 else max(raw[-1]["to"], last + ONSET_LEAD)
    out: list[dict[str, Any]] = []
    floor = 0.0
    for w, s, e in zip(raw, starts, ends):
        s = max(s, floor)
        e = max(e, s + 0.02)
        floor = e
        out.append({"word": w["word"], "start": round(s, 3), "end": round(e, 3)})
    return out


def sentences(words: list[dict[str, Any]], max_words: int = 24) -> list[dict[str, Any]]:
    """Readable lines with their start time."""
    lines: list[dict[str, Any]] = []
    fresh = True
    for w in words:
        if fresh:
            lines.append({"at": round(w["start"], 1), "text": w["word"]})
        else:
            lines[-1]["text"] += " " + w["word"]
        fresh = w["word"].rstrip("\"'”’").endswith((".", "!", "?", "。")) or len(lines[-1]["text"].split()) >= max_words
    return lines


def _silences(path: Path) -> list[tuple[float, float]]:
    from fcp_cli.core.media import detect_silence

    # Short and fairly loud limits: even the 0.1 s dips between words help place edges.
    found = detect_silence(path, noise_db=-38.0, min_duration=0.1)["silences"]
    return [(float(s["start"]), float(s["end"])) for s in found]


def transcribe(path: str | Path, *, model: str | None = None, language: str = "auto", prompt: str | None = None) -> dict[str, Any]:
    """Transcribe speech locally. Returns ``{"words", "language", "model"}``."""
    src = Path(path).expanduser().resolve()
    if not src.is_file():
        raise NotFoundError(f"File not found: {src}", code="file_not_found")
    tools = {t: shutil.which(t) for t in ("whisper-cli", "ffmpeg")}
    if missing := [t for t, p in tools.items() if p is None]:
        package = "whisper-cpp" if "whisper-cli" in missing else "ffmpeg"
        raise ToolError(f"{missing[0]} is required", code="missing_tool", hint=f"Install it with: brew install {package}")
    model_path = find_model(model)
    with tempfile.TemporaryDirectory() as tmp:
        wav, out = Path(tmp) / "a.wav", Path(tmp) / "out"
        conv = subprocess.run([str(tools["ffmpeg"]), "-v", "error", "-y", "-i", str(src), "-vn", "-ar", "16000", "-ac", "1", str(wav)], capture_output=True, text=True, check=False)
        if conv.returncode != 0:
            raise ToolError(f"Could not read audio from {src.name}: {conv.stderr.strip()[:300]}")
        cmd = [str(tools["whisper-cli"]), "-m", str(model_path), "-f", str(wav), "-l", language, "-ojf", "-of", str(out), "-np"]
        if prompt:
            cmd += ["--prompt", prompt]
        preset = _dtw_preset(model_path)
        # Alignment data cannot be combined with flash attention.
        tries = [[*cmd, "-nfa", "-dtw", preset], cmd] if preset else [cmd]
        for attempt in tries:
            run = subprocess.run(attempt, capture_output=True, text=True, errors="replace", check=False)
            if run.returncode == 0 and out.with_suffix(".json").is_file():
                break
        else:
            raise ToolError(f"Speech recognition failed: {run.stderr.strip()[-300:]}")
        data = json.loads(out.with_suffix(".json").read_text(encoding="utf-8", errors="replace"))
        tokens = [t for seg in data["transcription"] for t in seg["tokens"]]
        words = words_from_tokens(tokens, _silences(wav))
    if not words:
        raise ToolError(f"No speech found in {src.name}", code="no_speech")
    return {"file": str(src), "language": data.get("result", {}).get("language"), "model": model_path.name, "words": words}

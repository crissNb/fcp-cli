"""Shared fakes and builders: projects with media that does not need to exist on disk."""

from __future__ import annotations

from contextlib import contextmanager
from pathlib import Path
import tempfile
from typing import Any, Iterator
from unittest.mock import patch

from fcp_cli.core.document import FCPDocument
from fcp_cli.core.media import MediaInfo
from fcp_cli.core.selectors import resolve_one
from fcp_cli.core.timecode import RationalTime

_FILES = tempfile.TemporaryDirectory()
SOUND = str(Path(_FILES.name) / "hit.wav")  # sound lookups check that a file exists
Path(SOUND).touch()

AUDIO = (".mp3", ".wav", ".caf", ".m4a", ".aif", ".aiff")
STILL = (".png", ".jpg", ".jpeg")


def fake_media(path: str | Path, duration: str = "60s") -> MediaInfo:
    p = Path(path)
    ext = p.suffix.lower()
    common: dict[str, Any] = {"path": str(p), "uri": f"file://{p}", "name": p.stem}
    if ext in AUDIO:
        return MediaInfo(**common, media_kind="audio_only", duration=RationalTime.parse(duration), audio_codec="mp3",
                         audio_channels=2, audio_sample_rate=48000, audio_streams=1)
    if ext in STILL:
        return MediaInfo(**common, media_kind="still", duration=RationalTime.parse("0s"), width=1920, height=1080, video_streams=1)
    return MediaInfo(**common, media_kind="video_audio", duration=RationalTime.parse(duration), width=1920, height=1080,
                     frame_duration=RationalTime.parse("1/60s"), fps=60.0, video_codec="hevc", audio_codec="aac",
                     audio_channels=2, audio_sample_rate=48000, audio_streams=1, video_streams=1, color_space="1-1-1 (Rec. 709)")


@contextmanager
def fake_probe() -> Iterator[None]:
    """Replace ffprobe everywhere an operation looks at media."""
    import importlib

    targets = []
    for mod in ("timeline_ops", "audio_ops", "gag_ops", "montage_ops", "story_ops"):
        try:
            m = importlib.import_module(f"fcp_cli.ops.{mod}")
        except ImportError:
            continue
        if hasattr(m, "probe_media"):
            targets.append(patch(f"fcp_cli.ops.{mod}.probe_media", side_effect=fake_media))
    targets.append(patch("fcp_cli.ops.audio_ops.analyze_loudness", return_value={"integrated_lufs": -14.0}))
    for t in targets:
        t.start()
    try:
        yield
    finally:
        for t in targets:
            t.stop()


@contextmanager
def project(clips: int = 1, seconds: float = 10, **kw: Any) -> Iterator[FCPDocument]:
    """A 1920x1080, 60 fps project holding ``clips`` video clips of ``seconds`` each."""
    from fcp_cli.ops.timeline_ops import add_clip

    with tempfile.TemporaryDirectory() as tmp, fake_probe():
        doc = FCPDocument.create(Path(tmp) / "p.fcpxml", project_name="Test", fps=60, **kw)
        for _ in range(clips):
            add_clip(doc, "/tmp/v.mov", in_time="5s", duration=f"{seconds}s")
        yield doc


def element(doc: FCPDocument, selector: str) -> Any:
    return resolve_one(doc.sequence, selector, frame_duration=doc.frame_duration).element


def keyframes(el: Any, owner: str, name: str) -> list[tuple[float, tuple[float, ...]]]:
    """``[(seconds, values)]`` for one animated parameter."""
    host = el.find(owner)
    for param in host.findall("param") if host is not None else []:
        if param.attrib.get("name") == name:
            return [
                (RationalTime.parse(k.attrib["time"]).to_seconds(), tuple(float(v) for v in k.attrib["value"].replace("dB", "").split()))
                for k in param.iter("keyframe")
            ]
    return []


def secs(raw: str) -> float:
    return RationalTime.parse(raw).to_seconds()

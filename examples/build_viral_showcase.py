"""Reproducible end-to-end showcase builder using synthetic ffmpeg media via fcp-cli commands."""

from __future__ import annotations

import argparse
import json
from pathlib import Path
import shutil
import subprocess
import tempfile

DEFAULT_EVENT = "fcp-cli-e2e-demo"
DEFAULT_PROJECT = "fcp-cli Viral Showcase"


def _run(args: list[str]) -> dict:
    cmd = ["fcp-cli", "--json", *args]
    proc = subprocess.run(cmd, capture_output=True, text=True, check=False)
    if proc.returncode != 0:
        raise RuntimeError(
            f"Command failed ({proc.returncode}): {' '.join(cmd)}\n"
            f"stdout: {proc.stdout}\nstderr: {proc.stderr}"
        )
    return json.loads(proc.stdout) if proc.stdout.strip() else {}


def _ffmpeg(args: list[str]) -> None:
    if not shutil.which("ffmpeg"):
        raise RuntimeError("ffmpeg is required to generate synthetic showcase media")
    cmd = ["ffmpeg", "-y", "-hide_banner", "-loglevel", "error", *args]
    proc = subprocess.run(cmd, capture_output=True, text=True, check=False)
    if proc.returncode != 0:
        raise RuntimeError(f"ffmpeg failed ({proc.returncode}): {' '.join(cmd)}\nstderr: {proc.stderr}")


def generate_synthetic_media(media_dir: Path) -> dict[str, Path]:
    """Generate lightweight 100% synthetic demo assets in media_dir using ffmpeg."""
    media_dir.mkdir(parents=True, exist_ok=True)
    paths = {
        "gameplay": media_dir / "gameplay.mp4",
        "broll": media_dir / "broll.mov",
        "voiceover": media_dir / "voiceover.wav",
        "music": media_dir / "music.mp3",
        "shot_a": media_dir / "shot_a.png",
        "shot_b": media_dir / "shot_b.png",
        "shot_c": media_dir / "shot_c.png",
    }

    if not paths["gameplay"].is_file():
        _ffmpeg([
            "-f", "lavfi", "-i", "testsrc2=size=1920x1080:rate=60:duration=12",
            "-f", "lavfi", "-i", "sine=frequency=440:sample_rate=48000:duration=12",
            "-ac", "2", "-c:v", "libx264", "-preset", "ultrafast", "-pix_fmt", "yuv420p",
            "-c:a", "aac", "-shortest", str(paths["gameplay"]),
        ])

    if not paths["broll"].is_file():
        _ffmpeg([
            "-f", "lavfi", "-i", "smptebars=size=1920x1080:rate=60:duration=20",
            "-f", "lavfi", "-i", "sine=frequency=330:sample_rate=48000:duration=20",
            "-ac", "2", "-c:v", "libx264", "-preset", "ultrafast", "-pix_fmt", "yuv420p",
            "-c:a", "aac", "-shortest", str(paths["broll"]),
        ])

    if not paths["voiceover"].is_file():
        _ffmpeg([
            "-f", "lavfi", "-i", "sine=frequency=220:sample_rate=48000:duration=25",
            "-ac", "1", "-c:a", "pcm_s16le", str(paths["voiceover"]),
        ])

    if not paths["music"].is_file():
        _ffmpeg([
            "-f", "lavfi", "-i", "sine=frequency=523.25:sample_rate=48000:duration=30",
            "-ac", "2", "-c:a", "libmp3lame", "-q:a", "6", str(paths["music"]),
        ])

    colors = {
        "shot_a": "#1e293b",
        "shot_b": "#0f766e",
        "shot_c": "#4338ca",
    }
    for key, color in colors.items():
        if not paths[key].is_file():
            _ffmpeg([
                "-f", "lavfi", "-i", f"color=c={color}:size=1920x1080:duration=1",
                "-frames:v", "1", str(paths[key]),
            ])

    return paths


def _resolve_media(media_root: Path | None, fallback_dir: Path) -> dict[str, Path]:
    if media_root is None:
        return generate_synthetic_media(fallback_dir)
    expected = {
        "gameplay": media_root / "gameplay.mp4",
        "broll": media_root / "broll.mov",
        "voiceover": media_root / "voiceover.wav",
        "music": media_root / "music.mp3",
        "shot_a": media_root / "shot_a.png",
        "shot_b": media_root / "shot_b.png",
        "shot_c": media_root / "shot_c.png",
    }
    if all(p.is_file() for p in expected.values()):
        return expected
    return generate_synthetic_media(media_root)


def build_showcase(
    output_xml: Path,
    *,
    media_root: Path | None = None,
    event_name: str = DEFAULT_EVENT,
    project_name: str = DEFAULT_PROJECT,
) -> dict:
    media = _resolve_media(media_root, output_xml.parent / "demo_media")
    gameplay = media["gameplay"]
    broll_mov = media["broll"]
    voiceover = media["voiceover"]
    music = media["music"]
    shot_a = media["shot_a"]
    shot_b = media["shot_b"]
    shot_c = media["shot_c"]

    xml = str(output_xml)

    # 1. Create 1080p60 project
    _run(["project", "create", xml, "--name", project_name, "--event", event_name, "--format", "1080p", "--fps", "60"])

    # 2. Primary spine clips (video+audio, still)
    _run(["clip", "add", xml, str(gameplay), "--in", "1s", "--duration", "8s", "--name", "Hook Gameplay"])
    _run(["clip", "add", xml, str(broll_mov), "--in", "1s", "--duration", "8s", "--name", "Main Broll"])
    _run(["clip", "add", xml, str(broll_mov), "--in", "5s", "--duration", "6s", "--name", "SlowMo Reveal"])
    _run(["clip", "add", xml, str(shot_a), "--duration", "4s", "--name", "Feature Still"])
    _run(["clip", "add", xml, str(broll_mov), "--in", "10s", "--duration", "8s", "--name", "Speed Ramp Run"])
    _run(["clip", "add", xml, str(broll_mov), "--in", "14s", "--duration", "5s", "--name", "Whip Pan Outro"])

    # 3. Blade jump cuts on hook clip & J/L split edits on b-roll
    _run(["clip", "blade", xml, "@0", "3s", "5.5s"])
    _run(["clip", "jcut", xml, "@3", "0.5s"])
    _run(["clip", "lcut", xml, "@4", "0.5s"])

    # 4. Speed retiming (2x fast, 0.5x slow-mo optical flow, speed ramp, freeze)
    _run(["speed", "set", xml, "@1", "2.0", "--quality", "floor"])
    _run(["speed", "set", xml, "@4", "0.5", "--quality", "optical-flow"])
    ramp_segs = json.dumps([
        {"src_duration": "2s", "rate": 1.0},
        {"src_duration": "4s", "rate": 3.0},
        {"src_duration": "2s", "rate": 0.5},
    ])
    _run(["speed", "ramp", xml, "@6", "--segments", ramp_segs, "--quality", "optical-flow"])
    _run(["speed", "freeze", xml, "@2", "--at", "1s", "--hold", "1s"])

    # 5. Screen movement effects (zoom, punch, shake, ken-burns, whip-pan, drift, pop-in, pip)
    _run(["motion", "zoom-in", xml, "@0", "--from", "1.0", "--to", "1.16"])
    _run(["motion", "zoom-punch", xml, "@3", "--at", "1s", "--peak", "1.24", "--settle", "1.12"])
    _run(["motion", "shake", xml, "@3", "--style", "impact", "--at", "1s", "--duration", "0.4"])
    _run(["motion", "ken-burns", xml, "@5", "--focal-x", "0.5", "--focal-y", "0.45", "--zoom", "1.28"])
    _run(["motion", "whip-pan", xml, "@7", "--direction", "left"])

    # 6. Connected overlays (mono voiceover on lane -1, PNG B-roll & PiP on lane 1)
    _run(["clip", "overlay", xml, str(voiceover), "--at", "0s", "--in", "0s", "--duration", "24s", "--lane", "-1", "--audio-role", "dialogue", "--keep-audio", "--name", "Voiceover"])
    _run(["clip", "overlay", xml, str(shot_b), "--at", "4s", "--duration", "3s", "--lane", "1", "--scale", "0.5", "--name", "Feature Card"])
    _run(["motion", "pop-in", xml, "lane:1@0", "--final-scale", "0.5"])
    _run(["motion", "drift", xml, "lane:1@0"])
    _run(["clip", "overlay", xml, str(shot_c), "--at", "10s", "--duration", "3s", "--lane", "1", "--name", "Inset PiP"])
    _run(["motion", "pip", xml, "lane:1@1", "--layout", "top-right", "--scale", "0.3"])

    # 7. Video effects (blur, vignette, bad-tv, handheld)
    _run(["fx", "video", "add", xml, "@0", "vignette"])
    _run(["fx", "video", "add", xml, "@3", "handheld"])
    _run(["fx", "video", "add", xml, "@4", "gaussian-blur", "--param", "Amount=4"])
    _run(["fx", "video", "add", xml, "@6", "bad-tv"])

    # 8. Transitions (cross-dissolve, dip-to-color, flash)
    _run(["transition", "add", xml, "0", "cross-dissolve", "--duration", "0.4s"])
    _run(["transition", "add", xml, "3", "dip-to-color", "--duration", "0.5s"])
    _run(["transition", "add", xml, "5", "flash", "--duration", "0.3s"])

    # 9. Titles & kinetic word-by-word captions
    _run(["title", "add", xml, "I BUILT A GAME ENGINE", "--at", "0.2s", "--duration", "2.6s", "--template", "basic", "--font", "Arial Black", "--font-size", "82", "--animation", "pop-in"])
    _run(["title", "add", xml, "Devlog Showcase", "--at", "6s", "--duration", "2.5s", "--template", "lower-third", "--animation", "slide-up"])

    with tempfile.NamedTemporaryFile("w", suffix=".json", delete=False, encoding="utf-8") as tf:
        caps_path = Path(tf.name)
        json.dump([
            {"word": "WAIT", "start": 0.4, "end": 0.8},
            {"word": "FOR", "start": 0.8, "end": 1.1},
            {"word": "THIS", "start": 1.1, "end": 1.5},
            {"word": "INSANE", "start": 1.5, "end": 2.0},
            {"word": "TRANSITION", "start": 2.0, "end": 2.7},
        ], tf)
    try:
        _run(["title", "kinetic-captions", xml, str(caps_path), "--style", "hormozi", "--words", "2", "--lane", "3"])
    finally:
        caps_path.unlink(missing_ok=True)

    # 10. Audio enhancements (mono srcCh=1 automatically!) + AudioUnit + .effectBundle chain
    _run(["audio", "enhance", xml, "name:Voiceover", "--voice-isolation", "50", "--loudness", "15", "--eq", "voice_enhance"])
    _run(["fx", "audio", "add", xml, "name:Voiceover", "compressor"])
    _run(["fx", "audio", "add", xml, "@3", "telephone"])

    # 11. Background music + auto-ducking under dialogue
    _run(["audio", "music-add", xml, str(music), "--at", "0s", "--volume-db", "-10", "--fade-in", "0.8s", "--fade-out", "2s", "--lane", "-10"])
    _run(["audio", "duck", xml, "lane:-10@0", "--base-db", "-10", "--duck-db", "-22"])

    # 12. SFX hits on negative lanes
    _run(["sfx", "add", xml, "whoosh", "--at", "3s", "--volume-db", "-9"])
    _run(["sfx", "add", xml, "pop", "--at", "4s", "--volume-db", "-10"])
    _run(["sfx", "add", xml, "impact", "--at", "8s", "--volume-db", "-7"])

    # 13. Viral macros & chapter markers
    _run(["viral", "punch-moment", xml, "--at", "12s", "--text", "PLOT TWIST", "--sfx", "impact"])
    _run(["viral", "broll-insert", xml, str(shot_a), "--at", "18s", "--duration", "2.5s", "--lane", "2", "--scale", "0.75", "--motion", "pop-in"])
    _run(["marker", "chapter", xml, "Hook", "--at", "0s"])
    _run(["marker", "chapter", xml, "Main Demo", "--at", "8s"])
    _run(["marker", "chapter", xml, "Outro", "--at", "22s"])

    # 14. Validate & summarize
    validation = _run(["project", "validate", xml])
    summary = _run(["timeline", "inspect", xml])
    return {"xml": xml, "validation": validation, "summary": summary}


def main() -> int:
    ap = argparse.ArgumentParser(description="Build the fcp-cli viral showcase FCPXML using synthetic media.")
    ap.add_argument("--out", default="showcase_viral.fcpxml", help="Output .fcpxml path")
    ap.add_argument("--media-root", default=None, help="Directory containing or receiving synthetic media")
    ap.add_argument("--event", default=DEFAULT_EVENT)
    ap.add_argument("--project", default=DEFAULT_PROJECT)
    args = ap.parse_args()
    result = build_showcase(
        Path(args.out),
        media_root=Path(args.media_root) if args.media_root else None,
        event_name=args.event,
        project_name=args.project,
    )
    print(json.dumps({
        "xml": result["xml"],
        "valid": result["validation"]["valid"],
        "errors": result["validation"]["error_count"],
        "warnings": result["validation"]["warning_count"],
        "duration": result["summary"]["duration"],
        "spine_count": result["summary"]["spine_count"],
        "anchored_count": result["summary"]["anchored_count"],
        "transition_count": result["summary"]["transition_count"],
    }, indent=2))
    return 0 if result["validation"]["valid"] else 1


if __name__ == "__main__":
    raise SystemExit(main())

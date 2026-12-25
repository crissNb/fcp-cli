"""Unit tests for viral macros, transactional batch apply, recipes, and FCP import prep."""

from __future__ import annotations

import json
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

from fcp_cli.core.document import FCPDocument
from fcp_cli.core.media import MediaInfo
from fcp_cli.core.timecode import RationalTime
from fcp_cli.ops.batch_ops import apply_batch, list_recipes, run_recipe
from fcp_cli.ops.fcp_bridge import prepare_import_xml
from fcp_cli.ops.viral_ops import (
    viral_broll_insert,
    viral_censor_bleep,
    viral_jump_cut,
    viral_montage,
    viral_punch_moment,
    viral_speed_whoosh,
)


def _fake_video(name: str = "v", duration: str = "20s") -> MediaInfo:
    return MediaInfo(
        path=f"/tmp/{name}.mov",
        uri=f"file:///tmp/{name}.mov",
        name=name,
        media_kind="video_audio",
        duration=RationalTime.parse(duration),
        width=1920,
        height=1080,
        frame_duration=RationalTime.parse("1/60s"),
        fps=60.0,
        video_codec="hevc",
        audio_codec="aac",
        audio_channels=2,
        audio_sample_rate=48000,
        audio_streams=1,
        video_streams=1,
        color_space="1-1-1 (Rec. 709)",
    )


def _fake_audio(name: str = "music", duration: str = "40s") -> MediaInfo:
    return MediaInfo(
        path=f"/tmp/{name}.mp3",
        uri=f"file:///tmp/{name}.mp3",
        name=name,
        media_kind="audio_only",
        duration=RationalTime.parse(duration),
        audio_codec="mp3",
        audio_channels=2,
        audio_sample_rate=48000,
        audio_streams=1,
    )


class TestViralAndBatch(unittest.TestCase):
    def test_viral_macros_and_dtd(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            out = Path(tmp) / "viral.fcpxml"
            doc = FCPDocument.create(out, project_name="Viral Test", fps=60)
            with (
                patch("fcp_cli.ops.timeline_ops.probe_media", side_effect=lambda p: _fake_audio(Path(p).stem) if str(p).endswith((".mp3", ".caf", ".wav")) else _fake_video(Path(p).stem)),
                patch("fcp_cli.ops.audio_ops.probe_media", return_value=_fake_audio()),
                patch(
                    "fcp_cli.ops.viral_ops.detect_silence",
                    return_value={
                        "speech": [
                            {"start": 0.0, "end": 2.0, "duration": 2.0},
                            {"start": 3.5, "end": 6.0, "duration": 2.5},
                            {"start": 7.2, "end": 10.0, "duration": 2.8},
                        ]
                    },
                ),
            ):
                from fcp_cli.ops.timeline_ops import add_clip

                add_clip(doc, "/tmp/talk.mov", in_time="0s", duration="10s", audio_role="dialogue")
                jc = viral_jump_cut(doc, "@0", punch_in_scale=1.14)
                self.assertEqual(jc["kept_segments"], 3)
                self.assertGreaterEqual(jc["cuts_made"], 1)

                viral_punch_moment(doc, at_time="1s", text="BOOM!", flash=True)
                viral_broll_insert(doc, "/tmp/broll.mov", at_time="2.5s", duration="2s", motion="pop-in")
                viral_speed_whoosh(doc, "@1", fast_rate=3.0)
                viral_censor_bleep(doc, "@0", "0.5s", "0.3s")
                viral_montage(doc, ["/tmp/m1.mov", "/tmp/m2.mov"], clip_duration="1.2s", music_path="/tmp/bg.mp3")

            val = doc.save(validate=True)
            self.assertTrue(val.valid, val.to_dict())

    def test_batch_rollback_and_recipes(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            out = Path(tmp) / "batch.fcpxml"
            doc = FCPDocument.create(out, project_name="Batch Test", fps=60)
            with (
                patch("fcp_cli.ops.timeline_ops.probe_media", side_effect=lambda p: _fake_audio(Path(p).stem) if str(p).endswith((".mp3", ".caf", ".wav")) else _fake_video(Path(p).stem)),
                patch("fcp_cli.ops.audio_ops.probe_media", return_value=_fake_audio()),
            ):
                # Failing batch rolls back completely (spine stays empty)
                with self.assertRaises(ValueError):
                    apply_batch(
                        doc,
                        [
                            {"op": "clip.add", "media_path": "/tmp/a.mov", "duration": "3s"},
                            {"op": "nonexistent.op"},
                        ],
                    )
                self.assertEqual(doc.summary()["spine_count"], 0)

                recipes = list_recipes()
                names = {r["name"] for r in recipes}
                self.assertIn("youtube-devlog-hook", names)

                res = run_recipe(
                    doc,
                    "youtube-devlog-hook",
                    variables={"main_clip": "/tmp/devlog.mov", "music_file": "/tmp/song.mp3", "hook_title": "I BROKE IT"},
                )
                self.assertEqual(res["steps_executed"], 5)

            val = doc.save(validate=True)
            self.assertTrue(val.valid, val.to_dict())

    def test_prepare_import_xml_has_valid_import_options(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            src = Path(tmp) / "src.fcpxml"
            imp = Path(tmp) / "imp.fcpxml"
            doc = FCPDocument.create(src, project_name="Import Test", fps=60)
            doc.save(validate=True)
            out_p = prepare_import_xml(src, library_path="/Users/demo/Movies/Demo.fcpbundle", output_path=imp)
            text = out_p.read_text(encoding="utf-8")
            self.assertIn("<import-options>", text)
            self.assertIn('key="library location"', text)
            self.assertIn('key="suppress warnings" value="1"', text)


if __name__ == "__main__":
    unittest.main()

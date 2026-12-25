"""Unit tests for motion presets, transform keyframes, titles, kinetic captions, and native captions."""

from __future__ import annotations

from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

from fcp_cli.core.document import FCPDocument
from fcp_cli.core.media import MediaInfo
from fcp_cli.core.timecode import RationalTime
from fcp_cli.ops.motion_ops import (
    add_keyframes,
    apply_drift,
    apply_ken_burns,
    apply_pip,
    apply_pop_in,
    apply_shake,
    apply_slide,
    apply_whip_pan,
    apply_zoom,
    apply_zoom_punch,
)
from fcp_cli.ops.timeline_ops import add_clip, overlay_clip
from fcp_cli.ops.title_ops import add_kinetic_captions, add_title, import_srt_native_captions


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


class TestMotionAndTitles(unittest.TestCase):
    def test_all_motion_presets_and_dtd(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            out = Path(tmp) / "motion.fcpxml"
            doc = FCPDocument.create(out, project_name="Motion Test", fps=60)
            with patch("fcp_cli.ops.timeline_ops.probe_media", return_value=_fake_video()):
                for _ in range(8):
                    add_clip(doc, "/tmp/v.mov", in_time="1s", duration="3s")
                overlay_clip(doc, "/tmp/ov.mov", at_time="0.5s", duration="2s", lane=1)

            apply_zoom(doc, "@0", start_scale=1.0, end_scale=1.18)
            apply_zoom_punch(doc, "@1", at_rel="0.5s", peak_scale=1.25, settle_scale=1.12)
            apply_ken_burns(doc, "@2", focal_x=0.6, focal_y=0.4, zoom_factor=1.3)
            apply_shake(doc, "@3", style="impact", intensity=1.0, duration=0.4)
            apply_pop_in(doc, "@4", duration=0.25)
            apply_slide(doc, "@5", direction="right", mode="in")
            apply_whip_pan(doc, "@6", direction="left", add_blur=True)
            apply_drift(doc, "@7")
            apply_pip(doc, "lane:1@0", layout="top-right", scale=0.3)
            add_keyframes(doc, "@0", "opacity", [("0s", "0"), ("0.5s", "1")])

            val = doc.save(validate=True)
            self.assertTrue(val.valid, val.to_dict())

    def test_titles_and_kinetic_captions_and_dtd(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            out = Path(tmp) / "titles.fcpxml"
            srt = Path(tmp) / "subs.srt"
            srt.write_text(
                "1\n00:00:00,200 --> 00:00:01,400\nStop wasting time editing manually\n\n"
                "2\n00:00:01,500 --> 00:00:03,000\nLet agents cut it faster\n",
                encoding="utf-8",
            )
            doc = FCPDocument.create(out, project_name="Titles Test", fps=60)
            with patch("fcp_cli.ops.timeline_ops.probe_media", return_value=_fake_video()):
                add_clip(doc, "/tmp/v.mov", in_time="2s", duration="8s")

            add_title(doc, "WAIT FOR IT...", at_time="0.2s", duration="2s", template="basic", animation="pop-in")
            add_title(doc, "Level One", at_time="2.5s", duration="2.5s", template="lower-third", animation="slide-up")
            kc = add_kinetic_captions(doc, srt, style="hormozi", words_per_group=2, lane=3)
            self.assertEqual(kc["captions_created"], 10)
            nc = import_srt_native_captions(doc, srt, lane=4)
            self.assertEqual(nc["captions_imported"], 2)

            val = doc.save(validate=True)
            self.assertTrue(val.valid, val.to_dict())


if __name__ == "__main__":
    unittest.main()

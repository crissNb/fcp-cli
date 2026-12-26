"""Unit tests for timeline editing, cuts, overlays, compounds, markers, and speed retiming."""

from __future__ import annotations

from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

from helpers import element, project

from fcp_cli.core.document import FCPDocument, is_silent, silence
from fcp_cli.core.media import MediaInfo
from fcp_cli.core.selectors import collect_clips, resolve_one
from fcp_cli.core.timecode import RationalTime
from fcp_cli.ops.registry import call_op
from fcp_cli.ops.marker_ops import add_chapter_marker, add_marker, list_markers
from fcp_cli.ops.speed_ops import add_speed_ramp, freeze_frame, reverse_clip, set_speed
from fcp_cli.ops.timeline_ops import (
    add_clip,
    blade_clip,
    create_compound_clip,
    duplicate_clip,
    insert_gap,
    overlay_clip,
    remove_clip,
    reorder_clip,
    set_split_edit,
    trim_clip,
)


def _fake_video(name: str = "clipA", duration: str = "30s") -> MediaInfo:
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


def _fake_still(name: str = "shot") -> MediaInfo:
    return MediaInfo(
        path=f"/tmp/{name}.png",
        uri=f"file:///tmp/{name}.png",
        name=name,
        media_kind="still",
        duration=RationalTime.zero(),
        width=1280,
        height=720,
        video_codec="png",
        video_streams=1,
        color_space="1-1-1 (Rec. 709)",
    )


class TestTimelineAndSpeed(unittest.TestCase):
    def test_timeline_edits_and_dtd(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            out = Path(tmp) / "timeline.fcpxml"
            doc = FCPDocument.create(out, project_name="Timeline Test", fps=60)

            with patch("fcp_cli.ops.timeline_ops.probe_media", side_effect=lambda p: _fake_still(Path(p).stem) if str(p).endswith(".png") else _fake_video(Path(p).stem)):
                add_clip(doc, "/tmp/mainA.mov", in_time="2s", out_time="10s")
                add_clip(doc, "/tmp/mainB.mov", in_time="0s", duration="6s")
                add_clip(doc, "/tmp/thumb.png", duration="2s")

                # Overlay still on lane 1 at timeline 4s (inside mainA which has start=2s, offset=0s -> local offset=6s!)
                ov = overlay_clip(doc, "/tmp/callout.png", at_time="4s", duration="2s", scale=0.5, position=(300, 150))
                self.assertEqual(ov["local_offset"], "6s")
                self.assertEqual(ov["lane"], 1)

                # Blade mainA at clip-relative 3s and 5s -> 3 slices (3s, 2s, 3s)
                bl = blade_clip(doc, "@0", ["3s", "5s"])
                self.assertEqual(bl["parts_created"], 3)

                # J/L cut on second clip
                se = set_split_edit(doc, "@1", jcut_lead="0.5s", lcut_trail="0.5s")
                self.assertEqual(se["audioStart"], "9/2s")

                # Trim, duplicate, reorder, remove
                trim_clip(doc, "@2", trim_end="0.5s")
                duplicate_clip(doc, "@0")
                reorder_clip(doc, "@0", 1)
                remove_clip(doc, "@0", ripple=True)

                # Markers
                add_marker(doc, "Check cut", at_time="2s", note="tighten")
                add_chapter_marker(doc, "Part 1", at_time="0s")
                self.assertEqual(len(list_markers(doc)), 2)

                # Compound clip wrapping first 2 spine clips
                cmp_res = create_compound_clip(doc, 0, 1, name="Hook Compound")
                self.assertEqual(cmp_res["wrapped_clips"], 2)

            val = doc.save(validate=True)
            self.assertTrue(val.valid, val.to_dict())

    def test_speed_operations_and_dtd(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            out = Path(tmp) / "speed.fcpxml"
            doc = FCPDocument.create(out, project_name="Speed Test", fps=60)
            with patch("fcp_cli.ops.timeline_ops.probe_media", return_value=_fake_video("v1", "40s")):
                add_clip(doc, "/tmp/v1.mov", in_time="2s", duration="8s")
                add_clip(doc, "/tmp/v2.mov", in_time="0s", duration="6s")
                add_clip(doc, "/tmp/v3.mov", in_time="0s", duration="4s")
                add_clip(doc, "/tmp/v4.mov", in_time="0s", duration="4s")

            s1 = set_speed(doc, "@0", 2.0, quality="floor")
            self.assertEqual(s1["duration"], "4s")
            self.assertEqual(s1["start"], "1s")

            s2 = add_speed_ramp(
                doc,
                "@1",
                [
                    {"src_duration": "2s", "rate": 1.0},
                    {"src_duration": "2s", "rate": 4.0},
                    {"src_duration": "2s", "rate": 0.5},
                ],
                quality="optical-flow",
            )
            self.assertEqual(s2["duration"], "13/2s")

            s3 = freeze_frame(doc, "@2", at_rel_time="2s", hold_duration="1.5s")
            self.assertEqual(s3["duration"], "11/2s")

            s4 = reverse_clip(doc, "@3", rate=2.0)
            self.assertEqual(s4["duration"], "2s")

            # Verify offsets rippled cleanly
            c3 = resolve_one(doc.sequence, "@3")
            self.assertGreater(c3.timeline_offset.to_seconds(), 15.0)

            val = doc.save(validate=True)
            self.assertTrue(val.valid, val.to_dict())


class Muted(unittest.TestCase):
    """A muted clip keeps its sound, turned all the way down, so Final Cut Pro shows no volume that is not heard."""

    def test_muting_turns_the_volume_all_the_way_down(self) -> None:
        with tempfile.TemporaryDirectory() as tmp, patch("fcp_cli.ops.timeline_ops.probe_media", return_value=_fake_video()):
            doc = FCPDocument.create(Path(tmp) / "p.fcpxml", project_name="Test", fps=60)
            add_clip(doc, "/tmp/clipA.mov")
            clips = {}
            for name, muted, fast in (("muted fast", True, True), ("muted", True, False), ("loud fast", False, True), ("loud", False, False)):
                clips[name] = overlay_clip(doc, "/tmp/clipA.mov", at_time="1s", duration="4s", mute_audio=muted)["id"]
                if fast:
                    set_speed(doc, f"id:{clips[name]}", 2.0)
            doc.save(validate=False)
            again = FCPDocument.load(doc.path)
            found = {}
            for name, i in clips.items():
                el = resolve_one(again.sequence, f"id:{i}").element
                volume = el.find("adjust-volume")
                found[name] = (None if volume is None else volume.attrib["amount"], el.attrib.get("srcEnable"), is_silent(el))
            self.assertEqual(found, {
                "muted fast": ("-96dB", None, True), "muted": ("-96dB", None, True),
                "loud fast": (None, None, False), "loud": (None, None, False),
            })

    def test_a_picture_only_clip_from_final_cut_gets_its_volume_down_on_save(self) -> None:
        with tempfile.TemporaryDirectory() as tmp, patch("fcp_cli.ops.timeline_ops.probe_media", return_value=_fake_video()):
            doc = FCPDocument.create(Path(tmp) / "p.fcpxml", project_name="Test", fps=60)
            add_clip(doc, "/tmp/clipA.mov")
            i = overlay_clip(doc, "/tmp/clipA.mov", at_time="1s", duration="4s", mute_audio=False)["id"]
            resolve_one(doc.sequence, f"id:{i}").element.attrib["srcEnable"] = "video"
            doc.save(validate=False)
            el = resolve_one(FCPDocument.load(doc.path).sequence, f"id:{i}").element
            self.assertEqual((el.attrib["srcEnable"], el.find("adjust-volume").attrib["amount"]), ("video", "-96dB"))

    def test_silencing_replaces_fades_and_keyframes(self) -> None:
        with project() as doc:
            i = call_op(doc, "clip.overlay", {"media": "/tmp/a.mov", "at": 1, "duration": 2, "keep_audio": True}).value["id"]
            call_op(doc, "audio.volume", {"target": f"id:{i}", "db": -3, "fade_in": 0.5})
            el = resolve_one(doc.sequence, f"id:{i}").element
            self.assertFalse(is_silent(el))
            silence(el)
            self.assertTrue(is_silent(el))
            self.assertEqual(len(el.find("adjust-volume")), 0)


class CloseHoles(unittest.TestCase):
    def spans(self, doc) -> list[tuple[float, float]]:
        found = [c for c in collect_clips(doc.sequence) if c.lane == 1]
        return [(round(c.timeline_offset.to_seconds(), 3), round((c.timeline_offset + c.duration).to_seconds(), 3)) for c in found]

    def test_the_shot_before_runs_on(self) -> None:
        with project(clips=0) as doc:
            insert_gap(doc, "10s")
            overlay_clip(doc, "/tmp/v.mov", at_time=0, duration="2.9s", lane=1)
            overlay_clip(doc, "/tmp/v.mov", at_time=3, duration="3s", lane=1)
            overlay_clip(doc, "/tmp/v.mov", at_time=8, duration="2s", lane=1)
            self.assertEqual(call_op(doc, "clip.close_holes", {}).value, {"closed": 1, "left": []})
            self.assertEqual(self.spans(doc), [(0, 3), (3, 6), (8, 10)])  # two seconds of black are not a flicker

    def test_the_next_shot_starts_earlier_when_the_file_is_over(self) -> None:
        with project(clips=0) as doc:  # every file is 60 s long
            insert_gap(doc, "10s")
            overlay_clip(doc, "/tmp/v.mov", at_time=0, in_time="57.1s", duration="2.9s", lane=1)
            late = overlay_clip(doc, "/tmp/v.mov", at_time=3, in_time="5s", duration="7s", lane=1)["id"]
            call_op(doc, "clip.close_holes", {})
            self.assertEqual(self.spans(doc), [(0, 2.9), (2.9, 10)])
            self.assertEqual(element(doc, f"id:{late}").attrib["start"], "49/10s")

    def test_a_hole_nothing_can_cover_is_named(self) -> None:
        with project(clips=0) as doc:
            insert_gap(doc, "10s")
            overlay_clip(doc, "/tmp/v.mov", at_time=0, in_time="57.1s", duration="2.9s", lane=1)
            overlay_clip(doc, "/tmp/v.mov", at_time=3, duration="7s", lane=1)
            self.assertEqual(call_op(doc, "clip.close_holes", {}).value, {"closed": 0, "left": [2.9]})

    def test_a_card_grows_with_its_background(self) -> None:
        with project(clips=0) as doc:
            insert_gap(doc, "10s")
            call_op(doc, "clip.card", {"media": "/tmp/pic.png", "at": 0, "duration": 2.9, "background": "white"})
            overlay_clip(doc, "/tmp/v.mov", at_time=3, duration="7s")
            call_op(doc, "clip.close_holes", {})
            ends = {round((c.timeline_offset + c.duration).to_seconds(), 3) for c in collect_clips(doc.sequence) if c.lane > 0}
            self.assertEqual(ends, {3, 10})


if __name__ == "__main__":
    unittest.main()

"""One test per bug that shipped in 0.1.0."""

from __future__ import annotations

from pathlib import Path
import tempfile
import unittest

from helpers import element, keyframes, project

from fcp_cli.core.selectors import collect_clips
from fcp_cli.ops.audio_ops import add_music
from fcp_cli.ops.effects_ops import add_generator
from fcp_cli.ops.marker_ops import set_note
from fcp_cli.ops.motion_ops import apply_drift, apply_pip, apply_pop_in, apply_shake, apply_zoom, apply_zoom_punch, set_transform
from fcp_cli.ops.speed_ops import set_speed
from fcp_cli.ops.timeline_ops import blade_clip, overlay_clip
from fcp_cli.ops.title_ops import add_kinetic_captions, add_title, import_srt_native_captions
from fcp_cli.ops.viral_ops import viral_censor_bleep, viral_montage

WORDS = [{"word": "hello", "start": 0.5, "end": 1.0}, {"word": "there", "start": 1.0, "end": 1.5}]


class PositionsAreCanvasPixels(unittest.TestCase):
    """FCPXML positions are a percentage of frame height; the API takes pixels."""

    def test_transform(self) -> None:
        with project() as doc:
            set_transform(doc, "@0", position=(540, -324))
            self.assertEqual(element(doc, "@0").find("adjust-transform").attrib["position"], "50 -30")

    def test_overlay(self) -> None:
        with project() as doc:
            overlay_clip(doc, "/tmp/o.mov", at_time="1s", duration="2s", lane=1, position=(108, 216))
            self.assertEqual(element(doc, "lane:1@0").find("adjust-transform").attrib["position"], "10 20")

    def test_title(self) -> None:
        with project() as doc:
            add_title(doc, "hi", at_time="1s", duration="1s", lane=2, position=(0, -270))
            self.assertEqual(element(doc, "lane:2@0").find("adjust-transform").attrib["position"], "0 -25")

    def test_captions_stay_on_screen(self) -> None:
        with project() as doc:
            add_kinetic_captions(doc, WORDS, style="viral-bold", lane=3)
            y = float(element(doc, "lane:3@0").find("adjust-transform").attrib["position"].split()[1])
            self.assertGreater(y, -50)

    def test_split_screen_half_is_on_screen_and_cropped_to_half(self) -> None:
        with project() as doc:
            overlay_clip(doc, "/tmp/o.mov", at_time="1s", duration="2s", lane=1)
            apply_pip(doc, "lane:1@0", layout="left-half")
            el = element(doc, "lane:1@0")
            x = float(el.find("adjust-transform").attrib["position"].split()[0])
            self.assertAlmostEqual(x, -480 / 1080 * 100, places=2)
            # A quarter of a 16:9 frame's width is 44.4% of its height.
            self.assertAlmostEqual(float(el.find("adjust-crop/trim-rect").attrib["left"]), 44.444, places=2)


class AnimationsStack(unittest.TestCase):
    def test_drift_keeps_the_pop_in(self) -> None:
        with project() as doc:
            apply_pop_in(doc, "@0")
            apply_drift(doc, "@0")
            first = keyframes(element(doc, "@0"), "adjust-transform", "scale")[0][1][0]
            self.assertLess(first, 0.5)

    def test_second_punch_keeps_the_first(self) -> None:
        with project() as doc:
            apply_zoom_punch(doc, "@0", at_rel="1s", peak_scale=1.3)
            apply_zoom_punch(doc, "@0", at_rel="5s", peak_scale=1.3)
            peaks = [t for t, v in keyframes(element(doc, "@0"), "adjust-transform", "scale") if v[0] >= 1.29]
            self.assertEqual(len(peaks), 2)

    def test_shake_on_a_zoom_never_shows_the_frame_edge(self) -> None:
        with project() as doc:
            apply_zoom(doc, "@0", start_scale=1.0, end_scale=1.1)
            apply_shake(doc, "@0", at_rel="0s", duration=0.4)
            el = element(doc, "@0")
            scales = keyframes(el, "adjust-transform", "scale")
            moved = [t for t, v in keyframes(el, "adjust-transform", "position") if any(abs(c) > 0.01 for c in v)]
            self.assertTrue(moved)
            near = [v[0] for t, v in scales if moved[0] - 0.05 <= t <= moved[-1] + 0.05]
            self.assertTrue(near)
            self.assertGreater(min(near), 1.0)


class IdsAndNotes(unittest.TestCase):
    def test_stills_and_generators_have_ids(self) -> None:
        with project() as doc:
            overlay_clip(doc, "/tmp/pic.png", at_time="1s", duration="1s", lane=1)
            add_generator(doc, "gradient-blue", at_time="3s", duration="1s", lane=2)
            self.assertTrue(all(c.clip_id for c in collect_clips(doc.sequence)))

    def test_note_does_not_erase_the_id(self) -> None:
        with project() as doc:
            overlay_clip(doc, "/tmp/pic.png", at_time="1s", duration="1s", lane=1)
            before = [c.clip_id for c in collect_clips(doc.sequence)]
            set_note(doc, "retake this", target_selector="lane:1@0")
            self.assertTrue(all(before))
            self.assertEqual([c.clip_id for c in collect_clips(doc.sequence)], before)


class EditsKeepEverythingInSync(unittest.TestCase):
    def test_blade_does_not_copy_captions_into_every_part(self) -> None:
        with project() as doc, tempfile.TemporaryDirectory() as tmp:
            srt = Path(tmp) / "a.srt"
            srt.write_text("1\n00:00:01,000 --> 00:00:02,000\nhi\n", encoding="utf-8")
            import_srt_native_captions(doc, srt)
            blade_clip(doc, "@0", ["3s", "6s"])
            self.assertEqual(len(list(doc.sequence.iter("caption"))), 1)

    def test_speeding_up_a_clip_moves_what_is_attached_to_it(self) -> None:
        with project() as doc:
            overlay_clip(doc, "/tmp/o.mov", at_time="8s", duration="1s", lane=1)
            set_speed(doc, "@0", 2.0)
            clip = [c for c in collect_clips(doc.sequence) if c.lane == 1][0]
            self.assertAlmostEqual(clip.timeline_offset.to_seconds(), 4.0, places=2)

    def test_montage_after_existing_clips_puts_transitions_between_its_own_shots(self) -> None:
        with project(clips=2, seconds=3) as doc:
            viral_montage(doc, ["/tmp/a.mov", "/tmp/b.mov", "/tmp/c.mov"], clip_duration="2s")
            tags = [ch.tag for ch in doc.spine]
            self.assertEqual(tags[:3], ["asset-clip", "asset-clip", "asset-clip"])
            self.assertEqual(tags.count("transition"), 2)

    def test_censor_blurs_only_the_bleeped_moment(self) -> None:
        with project() as doc:
            viral_censor_bleep(doc, "@0", "2s", "0.5s")
            blurred = [c for c in collect_clips(doc.sequence) if c.element.find("filter-video") is not None]
            self.assertAlmostEqual(sum(c.duration.to_seconds() for c in blurred), 0.5, places=2)

    def test_second_song_does_not_sit_on_top_of_the_first(self) -> None:
        with project() as doc:
            add_music(doc, "/tmp/a.mp3", at_time="0s", duration="6s")
            add_music(doc, "/tmp/b.mp3", at_time="4s", duration="6s")
            lanes = [c.lane for c in collect_clips(doc.sequence) if c.lane < 0]
            self.assertEqual(len(set(lanes)), 2)


if __name__ == "__main__":
    unittest.main()

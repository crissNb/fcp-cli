"""The style audit: does an edit look like its profile says it should?"""

from __future__ import annotations

import unittest

from helpers import SOUND, element, project, secs

from fcp_cli import profiles
from fcp_cli.core.formats import resolve_format
from fcp_cli.ops.audio_ops import add_music, add_sfx, set_volume
from fcp_cli.ops.audit_ops import _items, _sections, audit
from fcp_cli.ops.effects_ops import add_solid
from fcp_cli.ops.registry import call_op
from fcp_cli.ops.motion_ops import apply_zoom_punch, set_transform
from fcp_cli.ops.timeline_ops import add_clip, insert_gap, overlay_clip
from fcp_cli.ops.title_ops import add_title


def codes(report: dict) -> set[str]:
    return {i["code"] for i in report["issues"]}


def targets(**t: object) -> profiles.Profile:
    base = profiles.load_profile("base")
    return profiles.Profile("test", {**base.data, "targets": t})


class Measurements(unittest.TestCase):
    def test_an_empty_project_does_not_pass(self) -> None:
        with project(clips=0) as doc:
            self.assertEqual([i["code"] for i in audit(doc)["issues"]], ["empty"])

    def test_a_moving_picture_that_uncovers_the_frame_is_reported(self) -> None:
        with project() as doc:
            call_op(doc, "motion.keyframe", {"target": "@0", "attr": "position", "points": [[1, [300, 0]], [2, [300, 0]]]})
            found = [i for i in audit(doc)["issues"] if i["code"] == "edge_visible"]
            self.assertEqual(len(found), 1)

    def test_a_zoom_that_stays_inside_the_picture_is_fine(self) -> None:
        with project() as doc:
            call_op(doc, "motion.zoom_to", {"target": "@0", "focus": [0.8, 0.2], "scale": 2.5, "at": 1})
            call_op(doc, "gag.smash_zoom", {"target": "@0", "at": 6, "sfx": None})
            self.assertEqual([i for i in audit(doc)["issues"] if i["code"] == "edge_visible"], [])

    def test_counts_per_minute(self) -> None:
        with project(clips=6, seconds=5) as doc:
            for t in (1, 7, 13):
                add_title(doc, "hey", at_time=t, duration="1s")
            add_sfx(doc, SOUND, at_time=2)
            m = audit(doc)["measured"]
            self.assertEqual(m["duration"], 30)
            self.assertEqual(m["titles_per_min"], 6)
            self.assertEqual(m["sfx_per_min"], 2)

    def test_a_visual_change_is_a_new_picture_not_an_audio_cut(self) -> None:
        with project(clips=1, seconds=30) as doc:
            for t in (5, 10, 15):
                overlay_clip(doc, "/tmp/pic.png", at_time=t, duration="2s", lane=1)
            # start of the video, three pictures in, three pictures out
            self.assertEqual(audit(doc)["measured"]["visual_changes_per_min"], 14)

    def test_voice_cuts_count_even_without_a_picture_change(self) -> None:
        with project(clips=0) as doc:
            for _ in range(6):
                add_clip(doc, "/tmp/voice.wav", duration="5s")
            self.assertEqual(audit(doc)["measured"]["voice_cuts_per_min"], 12)


class Problems(unittest.TestCase):
    def test_a_clip_longer_than_its_file_is_reported(self) -> None:
        with project() as doc:  # every file is 60 s long
            fits = overlay_clip(doc, "/tmp/fits.mov", at_time=0, in_time="55s", duration="5s")["id"]
            late = overlay_clip(doc, "/tmp/late.mov", at_time=5, in_time="57s", duration="4s")["id"]
            overlay_clip(doc, "/tmp/pic.png", at_time=0, duration="9s")
            found = {i["id"]: i for i in audit(doc)["issues"] if i["code"] == "runs_past_media"}
            self.assertEqual(set(found), {late}, fits)
            self.assertEqual((found[late]["severity"], found[late]["duration"]), ("problem", 1))

    def test_speed_counts_when_a_clip_is_compared_with_its_file(self) -> None:
        with project() as doc:
            a = overlay_clip(doc, "/tmp/late.mov", at_time=0, in_time="55s", duration="5s")["id"]
            call_op(doc, "speed.set", {"target": f"id:{a}", "rate": 2})
            self.assertNotIn("runs_past_media", codes(audit(doc)))

    def test_black_screen_is_reported_with_its_time(self) -> None:
        with project(clips=1, seconds=4) as doc:
            insert_gap(doc, "3s")
            add_clip(doc, "/tmp/v.mov", duration="4s")
            issue = next(i for i in audit(doc)["issues"] if i["code"] == "black_screen")
            self.assertEqual((issue["at"], issue["duration"]), (4, 3))

    def test_a_flicker_and_a_long_hole_are_mistakes_but_a_dramatic_second_is_not(self) -> None:
        for seconds, severity in ((0.3, "problem"), (1.2, "style"), (3, "problem")):
            with self.subTest(seconds=seconds), project(clips=1, seconds=4) as doc:
                insert_gap(doc, f"{seconds}s")
                add_clip(doc, "/tmp/v.mov", duration="4s")
                self.assertEqual([i["severity"] for i in audit(doc)["issues"] if i["code"] == "black_screen"], [severity])

    def test_flickers_between_pictures_are_one_problem_with_every_place(self) -> None:
        with project(clips=0) as doc:
            insert_gap(doc, "10s")
            for at, length in ((0, 2.9), (3, 1), (4, 1.95), (6, 4)):
                overlay_clip(doc, "/tmp/v.mov", at_time=at, duration=f"{length}s", lane=1)
            found = [i for i in audit(doc)["issues"] if i["code"] == "black_flicker"]
            self.assertEqual([(i["severity"], i["places"]) for i in found], [("problem", [[2.9, 0.1], [5.95, 0.05]])])
            self.assertIn("clip close-holes", found[0]["fix"])

    def test_text_over_a_solid_is_not_a_black_screen(self) -> None:
        with project(clips=1, seconds=4) as doc:
            insert_gap(doc, "3s")
            add_solid(doc, "black", at_time=4, duration=3)
            add_title(doc, "3 days later", at_time=4, duration=3)
            self.assertNotIn("black_screen", codes(audit(doc)))

    def test_a_long_still_moment_is_reported_until_something_moves(self) -> None:
        with project(clips=1, seconds=20) as doc, profiles.use(targets(max_still_seconds=8)):
            overlay_clip(doc, "/tmp/pic.png", at_time=0, duration="20s", lane=1)
            self.assertIn("nothing_moves", codes(audit(doc)))
            for t in (5, 10, 15):
                apply_zoom_punch(doc, "lane:1@0", at_rel=t)
            self.assertNotIn("nothing_moves", codes(audit(doc)))

    def test_text_off_the_screen(self) -> None:
        with project() as doc:
            add_title(doc, "gone", at_time=1, duration=1, position=(0, -900))
            self.assertIn("off_screen", codes(audit(doc)))

    def test_text_wider_than_the_screen(self) -> None:
        with project() as doc:
            add_title(doc, "this sentence is much too long to fit on one line of the screen", at_time=1, duration=2, font_size=120)
            add_title(doc, "short enough", at_time=5, duration=2, font_size=120)
            self.assertEqual([i["at"] for i in audit(doc)["issues"] if i["code"] == "text_too_wide"], [1])

    def test_two_things_in_the_same_layer_at_the_same_time(self) -> None:
        with project() as doc:
            overlay_clip(doc, "/tmp/a.mov", at_time=1, duration=3, lane=1)
            overlay_clip(doc, "/tmp/b.mov", at_time=2, duration=3, lane=1)
            self.assertIn("overlap", codes(audit(doc)))

    def test_music_louder_than_the_target(self) -> None:
        with project() as doc, profiles.use(targets(music_db=[-30, -18])):
            add_music(doc, "/tmp/m.mp3", volume_db=-6)
            self.assertIn("music_level", codes(audit(doc)))

    def test_full_frame_picture_that_does_not_reach_the_edges(self) -> None:
        with project() as doc:
            set_transform(doc, "@0", position=(300, 0))
            self.assertIn("edge_visible", codes(audit(doc)))

    def test_a_narrow_picture_at_full_height_does_not_cover_the_frame(self) -> None:
        with project() as doc:
            overlay_clip(doc, "/tmp/cutout.mov", at_time=2, duration=3, lane=1)
            asset = doc.get_asset(element(doc, "lane:1").attrib["ref"])
            asset.set("format", doc.get_or_create_format(resolve_format("900x1080", 60)))
            set_transform(doc, "lane:1", position=(600, 0))
            self.assertNotIn("edge_visible", codes(audit(doc)))
            self.assertEqual(len(_sections(_items(doc), 10, doc)[1][2]), 2)


class HandMadeSound(unittest.TestCase):
    """Editing by hand stacks sounds on one layer, and Final Cut Pro calls every file dropped in "dialogue"."""

    def test_sounds_may_overlap_on_one_layer(self) -> None:
        with project(clips=2) as doc:
            overlay_clip(doc, "/tmp/a.wav", at_time=1, duration="4s", lane=-1)
            overlay_clip(doc, "/tmp/b.wav", at_time=3, duration="4s", lane=-1)
            self.assertNotIn("overlap", codes(audit(doc)))

    def test_a_song_dropped_in_by_hand_counts_as_a_song(self) -> None:
        with project(clips=2) as doc:
            for n in (0, 1):
                set_volume(doc, f"@{n}", db=0)
            overlay_clip(doc, "/tmp/song.wav", at_time=1, duration="15s", audio_role="dialogue", volume_db=-20)
            report = audit(doc)
            self.assertEqual(report["measured"]["songs"], 1)
            issue = next(i for i in report["issues"] if i["code"] == "role")
            self.assertEqual(issue["severity"], "style")
            self.assertIn("audio role", issue["fix"])
            call_op(doc, "audio.role", {"target": "name:song", "role": "music"})
            report = audit(doc)
            self.assertEqual(report["measured"]["songs"], 1)
            self.assertNotIn("role", codes(report))

    def test_a_second_voice_is_still_a_voice(self) -> None:
        with project(clips=2) as doc:
            for n in (0, 1):
                set_volume(doc, f"@{n}", db=0)
            overlay_clip(doc, "/tmp/friend.wav", at_time=1, duration="15s", audio_role="dialogue", volume_db=-3)
            report = audit(doc)
            self.assertEqual(report["measured"]["songs"], 0)
            self.assertNotIn("role", codes(report))


class Roles(unittest.TestCase):
    def test_music_is_not_lowered_for_other_music(self) -> None:
        with project(clips=1, seconds=20) as doc:
            voice = element(doc, "@0")
            voice.attrib.update(duration="5s", audioRole="dialogue")
            set_volume(doc, "@0", db=0)
            overlay_clip(doc, "/tmp/bed.wav", at_time=0, duration="9s", audio_role="dialogue", volume_db=-20)
            song = add_music(doc, "/tmp/song.mp3", at_time=0, duration="18s", volume_db=-15)["id"]
            res = call_op(doc, "audio.duck", {"music_target": f"id:{song}"}).value
            self.assertEqual(res["windows"], 1)
            times = [k.attrib["time"] for k in element(doc, f"id:{song}").iter("keyframe")]
            self.assertLess(max(float(secs(t)) for t in times[:-1]), 6)

    def test_a_role_must_look_like_one(self) -> None:
        with project() as doc:
            for role in ("", "a.b.c", "."):
                with self.subTest(role=role), self.assertRaises(ValueError):
                    call_op(doc, "audio.role", {"target": "@0", "role": role})
            call_op(doc, "audio.role", {"target": "@0", "role": "music.calm"})
            self.assertEqual(element(doc, "@0").attrib["audioRole"], "music.calm")


class Targets(unittest.TestCase):
    def test_out_of_range_names_the_target_and_what_to_do(self) -> None:
        with project(clips=1, seconds=60) as doc, profiles.use(targets(titles_per_min=[4, 12])):
            issue = next(i for i in audit(doc)["issues"] if i["code"] == "titles_per_min")
            self.assertEqual((issue["measured"], issue["target"]), (0, [4, 12]))
            self.assertTrue(issue["fix"])

    def test_nothing_to_report_passes(self) -> None:
        with project(clips=6, seconds=3) as doc, profiles.use(targets(visual_changes_per_min=[10, 30])):
            for i in range(6):
                set_volume(doc, f"@{i}", db=0)
            report = audit(doc)
            self.assertEqual(report["issues"], [])
            self.assertTrue(report["passed"])


if __name__ == "__main__":
    unittest.main()

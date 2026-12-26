"""Comparing two versions of an edit by what is in them, not by the ids fcp-cli gave out."""

from __future__ import annotations

from contextlib import redirect_stdout
import io
import json
import unittest

from helpers import element, project

from fcp_cli.cli import main
from fcp_cli.core.document import FCPDocument
from fcp_cli.ops.audio_ops import add_music, set_volume
from fcp_cli.ops.compare_ops import compare
from fcp_cli.ops.timeline_ops import add_clip, blade_clip, insert_gap, overlay_clip, remove_clip, trim_clip
from fcp_cli.ops.title_ops import add_title


def second(doc: FCPDocument) -> FCPDocument:
    """A copy as an editing program would write it: same content, none of our ids."""
    copy = doc.clone()
    for el in copy.sequence.iter():
        for note in el.findall("note"):
            el.remove(note)
        for meta in el.findall("metadata"):
            el.remove(meta)
    return copy


class Compare(unittest.TestCase):
    def test_the_same_edit_without_ids_has_no_differences(self) -> None:
        with project(clips=4, seconds=5) as doc:
            overlay_clip(doc, "/tmp/pic.png", at_time=6, duration="2s")
            add_title(doc, "hello there", at_time=3, duration="1s")
            res = compare(doc, second(doc))
            self.assertEqual((res["changed"], res["added"], res["removed"], res["replaced"], res["shifts"]), ([], [], [], [], []))
            self.assertEqual(res["unchanged"], 6)

    def test_everything_after_a_removed_clip_is_shifted_not_changed(self) -> None:
        with project(clips=0) as doc:
            for name in ("a", "b", "c"):
                add_clip(doc, f"/tmp/{name}.mov", duration="4s")
            overlay_clip(doc, "/tmp/pic.png", at_time=9, duration="2s")
            new = second(doc)
            remove_clip(new, "@1")
            res = compare(doc, new)
            self.assertEqual([c["name"] for c in res["removed"]], ["b"])
            self.assertEqual((res["changed"], res["added"]), ([], []))
            self.assertEqual(res["shifts"], [{"at": 8.0, "by": -4.0}])

    def test_a_quieter_song_and_a_moved_picture(self) -> None:
        with project(clips=2) as doc:
            add_music(doc, "/tmp/song.mp3", at_time=0, duration="15s", volume_db=-15)
            overlay_clip(doc, "/tmp/pic.png", at_time=6, duration="2s", scale=0.5)
            new = second(doc)
            set_volume(new, "name:song", db=-21)
            pic = element(new, "name:pic")
            pic.attrib["offset"] = "12s"
            pic.find("adjust-transform").attrib["scale"] = "0.3 0.3"
            changed = {c["name"]: c["changes"] for c in compare(doc, new)["changed"]}
            self.assertEqual(changed["song"], {"volume_db": [-15.0, -21.0]})
            self.assertEqual(changed["pic"], {"moved": 1.0, "scale": [0.5, 0.3]})

    def test_a_clip_cut_in_two_with_the_middle_taken_out_is_one_change(self) -> None:
        with project(clips=1, seconds=10) as doc:
            new = second(doc)
            blade_clip(new, "@0", [4, 6])
            remove_clip(new, "@1")
            res = compare(doc, new)
            self.assertEqual((res["added"], res["removed"]), ([], []))
            self.assertEqual(res["changed"][0]["changes"], {"seconds": [10.0, 8.0], "pieces": 2})

    def test_a_picture_or_text_swapped_for_another_at_the_same_moment(self) -> None:
        with project(clips=2) as doc:
            add_title(doc, "first try", at_time=3, duration="1s")
            new = second(doc)
            remove_clip(new, "name:first")
            add_title(new, "before", at_time=3, duration="1s")
            res = compare(doc, new)
            self.assertEqual([(r["before"]["text"], r["after"]["text"]) for r in res["replaced"]], [("first try", "before")])
            self.assertEqual((res["added"], res["removed"]), ([], []))

    def test_the_habits_say_how_much_quieter_each_kind_of_sound_became(self) -> None:
        with project(clips=2) as doc:
            for n in range(3):
                add_music(doc, f"/tmp/song{n}.mp3", at_time=n * 6, duration="6s", volume_db=-15)
            new = second(doc)
            for n, db in enumerate((-21, -20, -15)):
                set_volume(new, f"name:song{n}", db=db)
            music = compare(doc, new)["habits"]["music"]
            self.assertEqual(music["clips"], [3, 3])
            self.assertEqual(music["volume_change_db"], -5.0)
            self.assertEqual(music["median_seconds"], [6.0, 6.0])

    def test_time_added_in_the_middle_is_reported_once(self) -> None:
        with project(clips=1, seconds=10) as doc:
            new = second(doc)
            blade_clip(new, "@0", [5])
            insert_gap(new, "1s", at_index=1)
            res = compare(doc, new)
            self.assertEqual(res["shifts"], [{"at": 5.0, "by": 1.0}])
            self.assertEqual(res["changed"][0]["changes"], {"pieces": 2})

    def test_a_sound_cut_together_with_its_picture_did_not_move(self) -> None:
        with project(clips=1, seconds=10) as doc:
            overlay_clip(doc, "/tmp/voice.wav", at_time=0, in_time="5s", duration="10s", audio_role="dialogue")
            overlay_clip(doc, "/tmp/pic.png", at_time=9, duration="1s")
            new = second(doc)
            remove_clip(new, "name:voice")
            blade_clip(new, "@0", [2, 4])
            remove_clip(new, "@1")
            for at, start, seconds in ((0, "5s", "2s"), (2, "9s", "6s")):
                overlay_clip(new, "/tmp/voice.wav", at_time=at, in_time=start, duration=seconds, audio_role="dialogue")
            res = compare(doc, new)
            self.assertEqual({c["name"]: c["changes"] for c in res["changed"]}, {n: {"seconds": [10.0, 8.0], "pieces": 2} for n in ("v", "voice")})
            self.assertEqual((res["added"], res["removed"], res["shifts"]), ([], [], [{"at": 4.0, "by": -2.0}]))

    def test_a_picture_without_sound_has_no_volume_to_change(self) -> None:
        with project(clips=1) as doc:
            overlay_clip(doc, "/tmp/broll.mov", at_time=1, duration="2s")
            doc.get_asset(element(doc, "lane:1").attrib["ref"]).attrib.pop("hasAudio", None)
            new = second(doc)
            clip = element(new, "lane:1")
            clip.attrib.pop("srcEnable", None)
            for volume in clip.findall("adjust-volume"):
                clip.remove(volume)
            self.assertEqual(compare(doc, new)["changed"], [])

    def test_a_trimmed_start(self) -> None:
        with project(clips=1, seconds=10) as doc:
            new = second(doc)
            trim_clip(new, "@0", trim_start="2s")
            self.assertEqual(compare(doc, new)["changed"][0]["changes"], {"seconds": [10.0, 8.0], "in": [5.0, 7.0]})

    def test_the_command_prints_and_returns_it(self) -> None:
        with project(clips=2) as doc:
            doc.save(validate=False)
            path = str(doc.path)
            out = io.StringIO()
            with redirect_stdout(out):
                self.assertEqual(main(["project", "diff", path, path, "--json"]), 0)
            self.assertEqual(json.loads(out.getvalue())["unchanged"], 2)
            out = io.StringIO()
            with redirect_stdout(out):
                main(["project", "diff", path, path])
            self.assertIn("2 clips are the same", out.getvalue())


if __name__ == "__main__":
    unittest.main()

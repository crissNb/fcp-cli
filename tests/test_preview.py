"""Previews: what is on screen at a moment, and a picture of it."""

from __future__ import annotations

from pathlib import Path
import shutil
import subprocess
import tempfile
import unittest

from fcp_cli.core.document import FCPDocument
from fcp_cli.core.preview import pick_times, render_sheet, scene
from fcp_cli.ops.registry import call_op
from helpers import project


def names(doc, t):
    return [i.get("name") for i in scene(doc, t)["items"]]


class Scene(unittest.TestCase):
    def test_items_come_bottom_to_top_and_only_while_visible(self) -> None:
        with project() as doc:
            call_op(doc, "clip.overlay", {"media": "/tmp/top.png", "at": 2, "duration": 2, "lane": 2})
            call_op(doc, "clip.overlay", {"media": "/tmp/mid.png", "at": 2, "duration": 2, "lane": 1})
            self.assertEqual(names(doc, 1), ["v"])
            self.assertEqual(names(doc, 3), ["v", "mid", "top"])
            self.assertEqual(names(doc, 4), ["v"])

    def test_sound_and_switched_off_clips_are_not_drawn(self) -> None:
        with project() as doc:
            call_op(doc, "audio.music_add", {"audio": "/tmp/m.mp3"})
            call_op(doc, "clip.overlay", {"media": "/tmp/a.png", "at": 0, "duration": 5, "lane": 1})
            call_op(doc, "clip.enable", {"target": "lane:1", "enabled": False})
            self.assertEqual(names(doc, 1), ["v"])

    def test_video_time_follows_start_and_speed(self) -> None:
        with project() as doc:  # the clip begins 5 s into its file
            self.assertAlmostEqual(scene(doc, 2)["items"][0]["source_time"], 7)
            call_op(doc, "speed.set", {"target": "@0", "rate": 2})
            self.assertAlmostEqual(scene(doc, 2)["items"][0]["source_time"], 9, places=2)

    def test_position_and_size_are_pixels_at_that_moment(self) -> None:
        with project() as doc:
            call_op(doc, "clip.overlay", {"media": "/tmp/a.png", "at": 0, "duration": 4, "lane": 1, "position": [300, 200], "scale": 0.5})
            it = scene(doc, 1)["items"][1]
            self.assertEqual([round(v) for v in (it["x"], it["y"], it["w"], it["h"])], [300, 200, 960, 540])
            call_op(doc, "motion.keyframe", {"target": "lane:1@0", "attr": "scale", "points": [[0, 1], [2, 2]]})
            self.assertAlmostEqual(scene(doc, 1)["items"][1]["w"], 1920 * 1.5, delta=2)

    def test_a_ken_burns_move_zooms_into_the_source(self) -> None:
        with project() as doc:
            call_op(doc, "motion.ken_burns", {"target": "@0", "zoom": 2})
            first, last = scene(doc, 0)["items"][0], scene(doc, 9.9)["items"][0]
            self.assertAlmostEqual(first["crop"][2] - first["crop"][0], 1, places=1)
            self.assertAlmostEqual(last["crop"][2] - last["crop"][0], 0.5, places=1)
            self.assertAlmostEqual(last["w"], 1920, delta=1)

    def test_text_keeps_its_style(self) -> None:
        with project() as doc:
            call_op(doc, "title.add", {"text": "hello", "at": 1, "duration": 2, "font": "Impact", "font_size": 90, "animation": "none", "position": [0, -300]})
            it = scene(doc, 2)["items"][-1]
            self.assertEqual((it["kind"], it["runs"][0]["text"], it["runs"][0]["font"], it["runs"][0]["size"], round(it["y"])), ("text", "hello", "Impact", 90, -300))

    def test_effects_that_cannot_be_drawn_are_listed(self) -> None:
        with project() as doc:
            call_op(doc, "fx.video.add", {"target": "@0", "effect": "black-and-white"})
            call_op(doc, "fx.video.add", {"target": "@0", "effect": "bad-tv"})
            s = scene(doc, 1)
            self.assertIn("hue=s=0", s["items"][0]["filters"])
            self.assertEqual(s["not_drawn"], ["Bad TV"])


class Times(unittest.TestCase):
    def test_even_spread_avoids_the_very_ends(self) -> None:
        self.assertEqual(pick_times(10, count=5), [1, 3, 5, 7, 9])

    def test_a_range_can_be_chosen(self) -> None:
        self.assertEqual(pick_times(100, count=2, begin=10, end=20), [12.5, 17.5])


@unittest.skipUnless(shutil.which("ffmpeg") and shutil.which("osascript"), "needs ffmpeg and macOS")
class Picture(unittest.TestCase):
    def test_drawn_colors_land_where_the_clips_are(self) -> None:
        with tempfile.TemporaryDirectory() as raw:
            tmp = Path(raw)
            for color, name in (("0x0000ff", "blue.mp4"), ("0xff0000", "red.mp4")):
                subprocess.run(["ffmpeg", "-v", "error", "-f", "lavfi", "-i", f"color={color}:s=640x360:d=2:r=30", "-pix_fmt", "yuv420p", str(tmp / name)], check=True)
            doc = FCPDocument.create(tmp / "p.fcpxml", project_name="P", fps=30)
            call_op(doc, "clip.add", {"media": str(tmp / "blue.mp4")})
            call_op(doc, "clip.overlay", {"media": str(tmp / "red.mp4"), "at": 0, "position": [-480, 0], "scale": 0.5})
            out = tmp / "sheet.png"
            res = render_sheet(doc, [1.0], out, columns=1, tile_width=480)
            self.assertEqual(res["tiles"], [{"tile": 1, "at": 1.0}])

            def pixel(x: int, y: int) -> tuple[int, ...]:
                got = subprocess.run(["ffmpeg", "-v", "error", "-i", str(out), "-vf", f"format=rgb24,crop=1:1:{x}:{y}", "-f", "rawvideo", "-"], capture_output=True, check=True)
                return tuple(got.stdout[:3])

            r, g, b = pixel(120, 135)
            self.assertTrue(r > 180 and b < 80, (r, g, b))
            r, g, b = pixel(400, 135)
            self.assertTrue(b > 180 and r < 80, (r, g, b))

    def test_a_small_tile_is_no_blurrier_than_the_real_frame(self) -> None:
        with tempfile.TemporaryDirectory() as raw:
            tmp = Path(raw)
            # Black left half, white right half. Amount 50 softens about 75 px each side of the edge in a 1920 px frame.
            subprocess.run(["ffmpeg", "-v", "error", "-f", "lavfi", "-i", "color=black:s=1920x1080", "-vf", "drawbox=x=960:w=960:h=1080:color=white:t=fill", "-frames:v", "1", str(tmp / "edge.png")], check=True)
            doc = FCPDocument.create(tmp / "p.fcpxml", project_name="P", fps=30)
            call_op(doc, "clip.add", {"media": str(tmp / "edge.png"), "duration": 2})
            call_op(doc, "fx.video.add", {"target": "@0", "effect": "gaussian-blur", "params": {"Amount": "50"}})
            out = tmp / "sheet.png"
            render_sheet(doc, [1.0], out, columns=1, tile_width=320)

            def gray(x: int) -> int:
                got = subprocess.run(["ffmpeg", "-v", "error", "-i", str(out), "-vf", f"format=gray,crop=1:1:{x}:90", "-f", "rawvideo", "-"], capture_output=True, check=True)
                return got.stdout[0]

            middle = 6 + 160  # 6 px margin, then the middle of the tile
            self.assertLess(gray(middle - 20), 12)  # 120 px from the edge in the real frame
            self.assertGreater(gray(middle + 20), 243)
            self.assertTrue(60 < gray(middle) < 195, gray(middle))  # still blurred at the edge


class SheetSize(unittest.TestCase):
    def test_a_vertical_sheet_is_no_taller_than_a_wide_one_needs(self) -> None:
        with tempfile.TemporaryDirectory() as tmp, project(clips=1, format_preset="shorts") as doc:
            res = render_sheet(doc, [0.5] * 12, Path(tmp) / "v.jpg")
            width, height = map(int, res["size"].split("x"))
            self.assertLessEqual(max(width, height), 2000)

    def test_many_columns_make_smaller_tiles(self) -> None:
        with tempfile.TemporaryDirectory() as tmp, project(clips=1) as doc:
            res = render_sheet(doc, [0.5] * 16, Path(tmp) / "w.jpg", columns=8)
            self.assertLessEqual(int(res["size"].split("x")[0]), 2000)


if __name__ == "__main__":
    unittest.main()

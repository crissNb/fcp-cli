"""What the look, gag, and montage operations actually put on the timeline."""

from __future__ import annotations

from pathlib import Path
import unittest
from unittest.mock import patch

from fcp_cli import profiles
from fcp_cli.core.document import is_silent
from fcp_cli.core.errors import FcpCliError, NotFoundError
from fcp_cli.core.geometry import parse_pair, read_curve
from fcp_cli.core.preview import scene
from fcp_cli.core.selectors import collect_clips, resolve_one
from fcp_cli.ops.audit_ops import audit
from fcp_cli.ops.registry import OPS, call_op
from helpers import SOUND, element, project, secs

BEATS = {"file": "m.mp3", "bpm": 120.0, "beat_interval": 0.5, "confidence": "high", "beats": [i * 0.5 for i in range(80)],
         "downbeats": [i * 2.0 for i in range(20)], "drops": [{"time": 4.0, "lift_db": 9.0}], "onsets": []}


def clips(doc, **want):
    out = []
    for c in collect_clips(doc.sequence):
        at, end = c.timeline_offset.to_seconds(), c.timeline_offset.to_seconds() + c.duration.to_seconds()
        row = {"name": c.name, "tag": c.element.tag, "lane": c.lane, "at": round(at, 2), "end": round(end, 2), "el": c.element, "id": c.clip_id}
        if all(row[k] == v for k, v in want.items()):
            out.append(row)
    return out


def curve(el, name):
    return [(round(t.to_seconds(), 3), v) for t, v in read_curve(el.find("adjust-transform"), name)]


class EveryExample(unittest.TestCase):
    """Each operation's documented example runs and gives a file Final Cut Pro accepts."""

    SETUP = {
        "clip.enable": [("title.add", {"text": "x", "at": 1, "lane": 2})],
        "fx.video.remove": [("fx.video.add", {"target": "@0", "effect": "gaussian-blur"})],
        "fx.video.toggle": [("fx.video.add", {"target": "@0", "effect": "gaussian-blur"})],
        "fx.audio.remove": [("fx.audio.add", {"target": "@0", "effect": "limiter"})],
        "transition.remove": [("transition.add", {"after": "0", "transition": "cross-dissolve"})],
        "audio.duck": [("audio.music_add", {"audio": "/tmp/music.mp3"})],
        "audio.drop": [("audio.music_add", {"audio": "/tmp/music.mp3"})],
        "clip.close_holes": [("clip.open_time", {"at": 5, "duration": 0.1}), ("clip.overlay", {"media": "/tmp/o.mov", "at": 3, "duration": 2, "lane": 2})],
    }

    def test_examples_run_and_validate(self) -> None:
        words = [{"word": w, "start": i * 0.4, "end": i * 0.4 + 0.4} for i, w in enumerate("this is a test of captions".split())]
        srt = Path(SOUND).with_name("captions.srt")
        srt.write_text("1\n00:00:00,500 --> 00:00:02,000\nHello there\n")
        silence = {"silences": [{"start": 7.0, "end": 8.0, "duration": 1.0}], "speech": [{"start": 0.0, "end": 7.0}, {"start": 8.0, "end": 60.0}], "duration": 60.0}
        for name, op in sorted(OPS.items()):
            params = dict(op.example or {})
            for key, value in params.items():
                kind = next((a.type for a in op.args if a.name == key), "")
                if kind == "words_file":
                    params[key] = words
                elif key == "srt":
                    params[key] = str(srt)
            with self.subTest(op=name), project(clips=6) as doc, \
                    patch("fcp_cli.ops.montage_ops.detect_beats", return_value=BEATS), \
                    patch("fcp_cli.ops.viral_ops.detect_beats", return_value=BEATS), patch("fcp_cli.ops.viral_ops.detect_silence", return_value=silence):
                for at in (12, 22, 32):
                    call_op(doc, "clip.overlay", {"media": "/tmp/o.mov", "at": at, "duration": 6, "lane": 1})
                for step, given in self.SETUP.get(name, []):
                    call_op(doc, step, given)
                before = doc.to_xml_bytes()
                call_op(doc, name, params)
                result = doc.save(validate=True)
                self.assertTrue(result.valid, result.to_dict())
                self.assertFalse(before == doc.to_xml_bytes(), "the example changed nothing")


class CaptionsFit(unittest.TestCase):
    def captions(self, *said: str) -> list[str]:
        words = [{"word": w, "start": i * 0.4, "end": i * 0.4 + 0.4} for i, w in enumerate(said)]
        with project(format_preset="shorts") as doc:
            call_op(doc, "title.kinetic_captions", {"source": words, "style": "viral-bold", "words": 2, "highlight": False})
            self.assertEqual([i for i in audit(doc)["issues"] if i["code"] == "text_too_wide"], [])
            return ["".join(c["el"].find("text").itertext()).strip().lower() for c in clips(doc, tag="title")]

    def test_words_that_do_not_fit_together_are_shown_one_by_one(self) -> None:
        self.assertEqual(self.captions("in", "every", "glass", "shatterable"), ["in every", "glass", "shatterable"])

    def test_there_is_room_for_the_bounce(self) -> None:
        words = [{"word": w, "start": i * 0.4, "end": i * 0.4 + 0.4} for i, w in enumerate(("entire", "planet"))]
        with project(format_preset="shorts") as doc:
            call_op(doc, "title.kinetic_captions", {"source": words, "style": "viral-bold", "words": 2, "font_size": 62, "uppercase": True, "highlight": False})
            self.assertEqual(len(clips(doc, tag="title")), 2)

    def test_one_very_long_word_is_made_smaller(self) -> None:
        self.assertEqual(self.captions("internationalization"), ["internationalization"])


class Layers(unittest.TestCase):
    def test_a_comparison_stays_clear_of_text_that_is_still_up(self) -> None:
        with project() as doc:
            call_op(doc, "title.add", {"text": "hm", "at": 1, "duration": 2, "lane": 2})
            call_op(doc, "clip.compare", {"media": ["/tmp/a.mov", "/tmp/b.mov"], "at": 2, "duration": 3, "labels": ["A", "B"]})
            self.assertEqual([i["message"] for i in audit(doc)["issues"] if i["severity"] == "problem"], [])


class NothingMatched(unittest.TestCase):
    """An agent must not be told a change worked when no clip was touched."""

    def test_empty_selections_are_errors(self) -> None:
        for op, params in (
            ("clip.enable", {"target": "lane:7"}),
            ("clip.remove", {"target": "range:5..9"}),
            ("audio.voice", {"target": "name:music", "db": 1}),
        ):
            with self.subTest(op=op), project() as doc:
                call_op(doc, "audio.music_add", {"audio": "/tmp/music.mp3"})
                with self.assertRaises(NotFoundError):
                    call_op(doc, op, params)


class Region(unittest.TestCase):
    """Screen recordings: show only the game view inside an editor window."""

    def test_the_region_fills_the_frame(self) -> None:
        with project() as doc:
            res = call_op(doc, "clip.overlay", {"media": "/tmp/rec.mov", "at": 1, "duration": 2, "region": [0.1, 0.2, 0.6, 0.7]}).value
            it = next(i for i in scene(doc, 2)["items"] if i["name"] == "rec")
            self.assertEqual([round(v, 3) for v in it["crop"]], [0.1, 0.2, 0.6, 0.7])
            self.assertAlmostEqual(it["w"], 1920, delta=1)
            self.assertAlmostEqual(it["h"], 1080, delta=1)
            self.assertTrue(res["id"])

    def test_a_card_shows_the_region_at_its_own_size(self) -> None:
        with project() as doc:
            call_op(doc, "clip.card", {"media": "/tmp/rec.mov", "at": 1, "duration": 2, "region": [0.1, 0.2, 0.6, 0.7], "scale": 0.5, "drift": False})
            it = next(i for i in scene(doc, 2)["items"] if i["name"] == "rec")
            self.assertAlmostEqual(it["w"], 960, delta=1)

    def test_montage_and_storyline_shots_take_regions(self) -> None:
        shot = {"file": "/tmp/rec.mov", "region": [0.1, 0.2, 0.6, 0.7]}
        with project(clips=0) as doc, patch("fcp_cli.ops.montage_ops.detect_beats", return_value=BEATS):
            call_op(doc, "montage.beat", {"media": [shot], "music": "/tmp/m.mp3", "shots": 2, "impact_sfx": None})
            self.assertAlmostEqual(scene(doc, 0.2)["items"][0]["crop"][0], 0.1, places=2)
        with project() as doc:
            call_op(doc, "clip.storyline", {"media": [shot, shot], "at": 1})
            self.assertAlmostEqual(scene(doc, 2)["items"][1]["crop"][0], 0.1, places=2)

    def test_a_clip_already_on_the_timeline_takes_a_region(self) -> None:
        with project() as doc:
            clip = resolve_one(doc.sequence, "@0", frame_duration=doc.frame_duration).element
            for region in ([0.0, 0.2, 0.5, 0.9], [0.1, 0.2, 0.6, 0.7]):  # the second one replaces the first
                call_op(doc, "motion.transform", {"target": "@0", "region": region})
            self.assertEqual(len(clip.findall("adjust-crop")), 1)
            it = scene(doc, 0.5)["items"][0]
            self.assertEqual([round(v, 3) for v in it["crop"]], [0.1, 0.2, 0.6, 0.7])
            self.assertAlmostEqual(it["w"], 1920, delta=1)
            self.assertEqual([i["message"] for i in audit(doc)["issues"] if i["severity"] == "problem"], [])

    def test_a_region_and_a_crop_do_not_mix(self) -> None:
        with project() as doc, self.assertRaises(FcpCliError):
            call_op(doc, "motion.transform", {"target": "@0", "region": [0.1, 0.2, 0.6, 0.7], "crop_rect": [1, 1, 1, 1]})

    def test_a_region_must_be_inside_the_picture(self) -> None:
        with project() as doc, self.assertRaises(FcpCliError):
            call_op(doc, "clip.overlay", {"media": "/tmp/rec.mov", "at": 1, "region": [0.6, 0.2, 0.1, 0.7]})


class Compare(unittest.TestCase):
    def test_two_clips_sit_side_by_side_with_labels_above(self) -> None:
        with project() as doc:
            res = call_op(doc, "clip.compare", {"media": ["/tmp/a.mov", "/tmp/b.mov"], "labels": ["Force", "VelocityChange"], "at": 2, "duration": 3}).value
            left, right = (resolve_one(doc.sequence, f"id:{i}", frame_duration=doc.frame_duration).element for i in res["ids"])
            lx, rx = (parse_pair(e.find("adjust-transform").attrib["position"], (0, 0))[0] for e in (left, right))
            self.assertAlmostEqual(lx, -rx, places=1)
            self.assertLess(lx, 0)
            self.assertIsNotNone(left.find("adjust-crop"))
            labels = clips(doc, tag="title")
            self.assertEqual([t["name"] for t in labels], ["Force", "VelocityChange"])
            for t, x in zip(labels, (lx, rx)):
                tx, ty = parse_pair(t["el"].find("adjust-transform").attrib["position"], (0, 0))
                self.assertAlmostEqual(tx, x, places=1)
                self.assertGreater(ty, 30)
            self.assertEqual({(c["at"], c["end"]) for c in clips(doc) if c["lane"] > 0}, {(2.0, 5.0)})

    def test_regions_are_centered_in_their_columns(self) -> None:
        with project() as doc:
            part = {"region": [0.1, 0.1, 0.5, 0.5]}
            res = call_op(doc, "clip.compare", {"media": [{"file": "/tmp/a.mov", **part}, {"file": "/tmp/b.mov", **part}], "at": 0, "duration": 2}).value
            shown = [i for i in scene(doc, 1)["items"] if i["name"] in ("a", "b")]
            for it, panel in zip(shown, res["panels"]):
                self.assertAlmostEqual(it["x"], panel["x"], delta=1)
                self.assertAlmostEqual(it["y"], 0, delta=1)
                self.assertAlmostEqual(it["w"], panel["width"], delta=1)
                self.assertAlmostEqual(it["h"], 0.68 * 1080, delta=1)

    def test_pieces_do_not_overlap(self) -> None:
        with project() as doc:
            res = call_op(doc, "clip.compare", {"media": ["/tmp/a.mov", "/tmp/b.mov", "/tmp/c.mov"], "at": 0, "duration": 2}).value
            edges = [(p["x"] - p["width"] / 2, p["x"] + p["width"] / 2) for p in res["panels"]]
            for (_, a), (b, _) in zip(edges, edges[1:]):
                self.assertLess(a, b)
            self.assertGreaterEqual(edges[0][0], -960)
            self.assertLessEqual(edges[-1][1], 960)


class Pane(unittest.TestCase):
    """clip.pane: a picture in a plain pane, over footage that is blurred and dimmed."""

    def test_the_footage_behind_is_blurred_and_fills_the_frame(self) -> None:
        with project() as doc:
            res = call_op(doc, "clip.pane", {"media": "/tmp/notes.png", "behind": "/tmp/game.mov", "behind_in": 7, "at": 2, "duration": 3}).value
            game = next(i for i in scene(doc, 3)["items"] if i["name"] == "game")
            self.assertTrue(any("gblur" in f for f in game["filters"]))
            self.assertGreaterEqual(game["w"], 1920)
            self.assertGreaterEqual(game["h"], 1080)
            self.assertAlmostEqual(game["source_time"], 8, places=2)
            self.assertLess(game["opacity"], 1)
            self.assertEqual({(c["at"], c["end"]) for c in clips(doc) if c["lane"] > 0}, {(2.0, 5.0)})
            self.assertEqual(element(doc, f"id:{res['id']}").attrib["name"], "notes")

    def test_nothing_under_the_dimmed_footage_shows_through(self) -> None:
        with project() as doc:
            call_op(doc, "clip.pane", {"media": "/tmp/notes.png", "behind": "/tmp/game.mov", "at": 2, "duration": 3})
            names = [i["name"] for i in scene(doc, 3)["items"]]
            self.assertEqual(names, ["v", "Backdrop (black)", "game", "Pane (white)", "notes"])

    def test_without_footage_it_blurs_what_is_on_screen(self) -> None:
        with project() as doc:
            call_op(doc, "clip.overlay", {"media": "/tmp/game.mov", "at": 1, "duration": 6, "in": 20})
            call_op(doc, "clip.pane", {"media": "/tmp/notes.png", "at": 2, "duration": 3})
            plain, blurred = [i for i in scene(doc, 4)["items"] if i["name"].startswith("game")]
            self.assertEqual(plain["filters"], [])
            self.assertTrue(any("gblur" in f for f in blurred["filters"]))
            self.assertAlmostEqual(blurred["source_time"], plain["source_time"], places=2)

    def test_without_footage_it_needs_a_shot_that_lasts_as_long_as_the_pane(self) -> None:
        with project() as doc:
            with self.assertRaises(FcpCliError) as caught:
                call_op(doc, "clip.pane", {"media": "/tmp/notes.png", "at": 8, "duration": 5})
            self.assertEqual(caught.exception.code, "nothing_behind")

    def test_the_pane_shows_an_even_edge_around_the_picture(self) -> None:
        with project() as doc:
            call_op(doc, "clip.pane", {"media": "/tmp/notes.png", "behind": "/tmp/game.mov", "at": 0, "duration": 2, "scale": 0.6, "padding": 0.05, "position": [100, 40]})
            items = {i["name"]: i for i in scene(doc, 1)["items"]}
            pane, notes = items["Pane (white)"], items["notes"]
            self.assertAlmostEqual(pane["w"] - notes["w"], 0.05 * 1080 * 2, delta=2)
            self.assertAlmostEqual(pane["h"] - notes["h"], 0.05 * 1080 * 2, delta=2)
            for it in (pane, notes):
                self.assertAlmostEqual(it["x"], 100, delta=1)
                self.assertAlmostEqual(it["y"], 40, delta=1)

    def test_the_pane_color_can_change(self) -> None:
        with project() as doc:
            call_op(doc, "clip.pane", {"media": "/tmp/notes.png", "behind": "/tmp/game.mov", "at": 0, "duration": 2, "color": "#202020"})
            self.assertIn("Pane (#202020)", [i["name"] for i in scene(doc, 1)["items"]])

    def test_it_covers_footage_on_a_higher_lane(self) -> None:
        for given in ({}, {"behind": "/tmp/other.mov"}):
            with self.subTest(given), project() as doc:
                call_op(doc, "clip.overlay", {"media": "/tmp/game.mov", "at": 1, "duration": 6, "lane": 3})
                call_op(doc, "clip.pane", {"media": "/tmp/notes.png", "at": 2, "duration": 3, **given})
                names = [i["name"] for i in scene(doc, 3)["items"]]
                self.assertEqual(names, ["v", "game", "Backdrop (black)", "other" if given else "game", "Pane (white)", "notes"])

    def test_the_footage_behind_is_silent(self) -> None:
        with project() as doc:
            call_op(doc, "clip.pane", {"media": "/tmp/notes.png", "behind": "/tmp/game.mov", "at": 0, "duration": 2})
            self.assertTrue(all(is_silent(c["el"]) for c in clips(doc, name="game")))


class StylePrefix(unittest.TestCase):
    def test_prefix_is_shown_but_not_put_in_the_chapter_marker(self) -> None:
        prof = profiles.Profile("t", profiles._deep_merge(profiles.active().data, {"text_styles": {"chapter-sub": {"prefix": "-\n"}}}))
        with profiles.use(prof), project() as doc:
            call_op(doc, "title.chapter_card", {"text": "Chapter 1", "subtitle": "Rigidbody", "at": 0, "sfx": None})
            shown = ["".join(t["el"].find("text").itertext()) for t in clips(doc, tag="title")]
            self.assertEqual(shown, ["Chapter 1", "-\nRigidbody"])
            self.assertEqual([m.attrib["value"] for m in doc.sequence.iter("chapter-marker")], ["Chapter 1: Rigidbody"])


class Looks(unittest.TestCase):
    def test_one_look_can_grade_every_shot_with_one_sound(self) -> None:
        with project(clips=3) as doc:
            res = call_op(doc, "look.apply", {"target": "all", "look": "sad"}).value
            self.assertEqual(len(res["ids"]), 3)
            shots = [c.element for c in collect_clips(doc.sequence) if c.lane == 0]
            self.assertEqual([len(s.findall("filter-video")) for s in shots], [len(shots[0].findall("filter-video"))] * 3)
            self.assertTrue(shots[0].findall("filter-video"))
            self.assertLessEqual(len([c for c in collect_clips(doc.sequence) if c.lane < 0]), 1)

    def test_a_blurred_background_goes_right_under_its_clip(self) -> None:
        with project() as doc:
            call_op(doc, "sfx.add", {"sfx": SOUND, "at": 1, "lane": -1})
            shot = call_op(doc, "clip.overlay", {"media": "/tmp/b.mov", "at": 1, "duration": 4, "lane": 1}).value["id"]
            call_op(doc, "title.add", {"text": "hi", "at": 2, "duration": 1, "lane": 2})
            call_op(doc, "look.blur_background", {"target": f"id:{shot}"})
            lanes = {c["name"]: c["lane"] for c in clips(doc) if c["lane"]}
            self.assertEqual((lanes["b (background)"], lanes["b"]), (1, 2))
            self.assertEqual([c["lane"] for c in clips(doc, tag="title")], [3])

    def test_every_shot_can_get_a_blurred_background(self) -> None:
        with project(clips=3) as doc:
            self.assertEqual(len(call_op(doc, "look.blur_background", {"target": "all"}).value["ids"]), 3)
            self.assertEqual(len([c for c in collect_clips(doc.sequence) if c.lane < 0]), 3)

    def test_look_on_part_of_a_clip_touches_only_that_part(self) -> None:
        with project() as doc:
            call_op(doc, "look.apply", {"target": "@0", "look": "sad", "at": 3, "duration": 2, "sfx": False})
            spine = clips(doc, lane=0)
            self.assertEqual([(c["at"], c["end"], c["el"].find("filter-video") is not None) for c in spine], [(0, 3, False), (3, 5, True), (5, 10, False)])

    def test_blurred_background_fills_the_frame_behind_the_clip(self) -> None:
        with project() as doc:
            call_op(doc, "look.blur_background", {"target": "@0"})
            other = [c for c in clips(doc) if c["el"].find("filter-video") is not None]
            self.assertEqual(len(other), 1)
            main = [c for c in clips(doc) if c["el"].find("filter-video") is None and c["tag"] == "asset-clip"][0]
            self.assertGreater(main["lane"], other[0]["lane"])
            self.assertEqual((other[0]["at"], other[0]["end"]), (main["at"], main["end"]))


class Gags(unittest.TestCase):
    def test_counter_ends_on_the_exact_number(self) -> None:
        with project() as doc:
            call_op(doc, "title.counter", {"to": 1000000, "at": 1, "duration": 2, "hold": 1, "prefix": "$", "tick_sfx": None, "end_sfx": None})
            steps = clips(doc, tag="title")
            texts = ["".join(s["el"].find("text").itertext()) for s in steps]
            self.assertEqual(texts[-1], "$1,000,000")
            values = [int(t.strip("$").replace(",", "")) for t in texts]
            self.assertEqual(values, sorted(values))
            self.assertAlmostEqual(steps[-1]["end"], 4.0, places=1)
            for a, b in zip(steps, steps[1:]):
                self.assertAlmostEqual(a["end"], b["at"], places=2)

    def test_counter_counts_down(self) -> None:
        with project() as doc:
            call_op(doc, "title.counter", {"from": 3, "to": 1, "at": 1, "duration": 0.5, "hold": 0.25, "tick_sfx": None, "end_sfx": None})
            texts = ["".join(s["el"].find("text").itertext()) for s in clips(doc, tag="title")]
            self.assertEqual(texts, ["3", "2", "1"])

    def test_a_meme_goes_exactly_where_it_is_told(self) -> None:
        with project() as doc:
            call_op(doc, "gag.meme", {"media": "/tmp/cat.png", "at": 1, "duration": 2, "layout": "corner", "position": [311, -219], "scale": 0.3, "motion": "none", "sfx": None})
            meme = next(c["el"] for c in clips(doc, tag="video") + clips(doc, tag="asset-clip") if c["el"].attrib.get("lane"))
            transform = meme.find("adjust-transform")
            x, y = parse_pair(transform.attrib["position"], (0, 0))
            self.assertAlmostEqual(x * 10.8, 311, delta=1)
            self.assertAlmostEqual(y * 10.8, -219, delta=1)
            self.assertEqual(parse_pair(transform.attrib["scale"], (1, 1)), (0.3, 0.3))

    def test_freeze_adds_time_and_keeps_the_rest_of_the_clip(self) -> None:
        with project(clips=2) as doc:
            call_op(doc, "gag.freeze", {"target": "@0", "at": 4, "hold": 1.5, "text": "me", "sfx": None})
            doc.recalculate_spine()
            spine = clips(doc, lane=0)
            self.assertAlmostEqual(spine[-1]["end"], 21.5, places=1)
            title = clips(doc, tag="title")[0]
            self.assertTrue(4 <= title["at"] and title["end"] <= 5.52, title)

    def test_a_connected_clip_plays_on_after_its_freeze(self) -> None:
        with project() as doc:
            shot = call_op(doc, "clip.overlay", {"media": "/tmp/b.mov", "at": 1, "duration": 6, "in": 10}).value["id"]
            call_op(doc, "gag.freeze", {"target": f"id:{shot}", "at": 2, "hold": 1.5, "text": "me", "sfx": None})
            parts = clips(doc, name="b")
            self.assertEqual([(p["at"], p["end"]) for p in parts], [(1, 3), (3, 4.5), (4.5, 7)])
            self.assertAlmostEqual(secs(parts[2]["el"].attrib["start"]), 12, places=2)

    def test_a_freeze_near_the_end_holds_until_the_end(self) -> None:
        with project() as doc:
            shot = call_op(doc, "clip.overlay", {"media": "/tmp/b.mov", "at": 1, "duration": 4}).value["id"]
            call_op(doc, "gag.freeze", {"target": f"id:{shot}", "at": 2, "hold": 1.7, "sfx": None})
            self.assertEqual([(p["at"], p["end"]) for p in clips(doc, name="b")], [(1, 3), (3, 5)])

    def test_replay_repeats_the_end_of_the_clip_slower(self) -> None:
        with project(clips=2) as doc:
            call_op(doc, "gag.replay", {"target": "@0", "length": 1, "speed": 0.5, "sfx": None})
            doc.recalculate_spine()
            self.assertAlmostEqual(clips(doc, lane=0)[-1]["end"], 22, places=1)

    def test_rewind_plays_the_moment_backwards(self) -> None:
        with project(clips=1) as doc:
            call_op(doc, "gag.rewind", {"target": "@0", "at": 2, "duration": 3, "speed": 3, "sfx": None})
            back = [c for c in clips(doc) if c["el"].find("timeMap") is not None]
            self.assertEqual(len(back), 1)
            points = [secs(t.attrib["value"]) for t in back[0]["el"].find("timeMap")]
            self.assertGreater(points[0], points[-1])

    def test_smash_zoom_steps_up_and_returns(self) -> None:
        with project() as doc:
            call_op(doc, "gag.smash_zoom", {"target": "@0", "at": 1, "sfx": None})
            values = [v[0] for _, v in curve(clips(doc, lane=0)[0]["el"], "scale")]
            self.assertEqual(values[0], 1)
            self.assertGreater(max(values), 2)

    def test_dramatic_zoom_silences_the_music_for_the_moment(self) -> None:
        with project() as doc:
            call_op(doc, "audio.music_add", {"audio": "/tmp/music.mp3", "fade_in": 0, "fade_out": 0})
            call_op(doc, "gag.dramatic_zoom", {"target": "@0", "at": 3, "duration": 2, "sfx": None})
            music = [c for c in clips(doc) if c["el"].attrib.get("audioRole", "").startswith("music")]
            keys = [(secs(k.attrib["time"]) - secs(m["el"].attrib.get("start", "0s")) + m["at"], float(k.attrib["value"].replace("dB", ""))) for m in music for k in m["el"].iter("keyframe")]
            quiet = [t for t, db in keys if db <= -60]
            self.assertTrue(quiet, keys)
            self.assertAlmostEqual(min(quiet), 3, delta=0.15)

    def test_card_stack_lands_one_after_another_and_leaves_together(self) -> None:
        with project() as doc:
            call_op(doc, "gag.card_stack", {"media": ["/tmp/a.png", "/tmp/b.png", "/tmp/c.png"], "at": 1, "every": 0.5, "hold": 2, "sfx": None})
            cards = [c for c in clips(doc) if c["lane"] > 0]
            self.assertEqual([c["at"] for c in cards], [1, 1.5, 2])
            self.assertEqual(len({c["end"] for c in cards}), 1)
            self.assertEqual(len({c["lane"] for c in cards}), 3)

    def test_callout_points_at_the_spot(self) -> None:
        with project() as doc:
            res = call_op(doc, "callout.add", {"point": [0.75, 0.25], "at": 1, "kind": "ring", "sfx": None, "poke": False}).value
            el = resolve_one(doc.sequence, f"id:{res['id']}", frame_duration=doc.frame_duration).element
            x, y = parse_pair(el.find("adjust-transform").attrib["position"], (0, 0))
            self.assertAlmostEqual(x, 0.25 * 1920 / 1080 * 100, delta=1)
            self.assertAlmostEqual(y, 25, delta=1)

    def test_callout_label_stays_clear_of_the_arrow(self) -> None:
        import math

        for angle in (225, 180, 90, 45):
            with self.subTest(angle=angle), project() as doc:
                res = call_op(doc, "callout.add", {"point": [0.5, 0.5], "at": 1, "angle": angle, "size": 0.2, "text": "this one", "sfx": None}).value
                el = resolve_one(doc.sequence, f"id:{res['title_id']}", frame_duration=doc.frame_duration).element
                x, y = (v * 10.8 for v in parse_pair(el.find("adjust-transform").attrib["position"], (0, 0)))
                size = float(el.find("text-style-def/text-style").attrib["fontSize"])
                tail = 0.2 * 1080 * 1.12  # the arrow pulls back by 12% while poking
                tx, ty = -math.cos(math.radians(angle)) * tail, -math.sin(math.radians(angle)) * tail
                clear = abs(tx - x) >= len("this one") * 0.25 * size or abs(ty - y) >= size / 2
                self.assertTrue(clear, (x, y, tx, ty))

    def test_card_covers_the_frame_with_its_background(self) -> None:
        with project() as doc:
            call_op(doc, "clip.card", {"media": "/tmp/a.png", "at": 2, "duration": 3, "scale": 0.5})
            back, card = sorted((c for c in clips(doc) if c["lane"] > 0), key=lambda c: c["lane"])
            self.assertIn("Backdrop", back["name"])
            self.assertEqual((back["at"], back["end"]), (card["at"], card["end"]))


class Punch(unittest.TestCase):
    def test_a_punch_grows_from_the_size_the_clip_already_has(self) -> None:
        with project() as doc:
            call_op(doc, "clip.overlay", {"media": "/tmp/a.png", "at": 0, "duration": 5, "lane": 1, "scale": 0.5})
            call_op(doc, "motion.zoom_punch", {"target": "lane:1@0", "at": 1, "peak": 1.2, "settle": 1.0})
            values = [round(v[0], 2) for _, v in curve(clips(doc, lane=1)[0]["el"], "scale")]
            self.assertEqual((values[0], max(values), values[-1]), (0.5, 0.6, 0.5))


class Montage(unittest.TestCase):
    def test_cuts_land_on_beats_and_the_drop(self) -> None:
        with project(clips=0) as doc, patch("fcp_cli.ops.montage_ops.detect_beats", return_value=BEATS):
            call_op(doc, "montage.beat", {"media": ["/tmp/a.mov", "/tmp/b.mov", "/tmp/c.mov"], "music": "/tmp/m.mp3", "shots": 8, "impact_sfx": None})
            doc.recalculate_spine()
            starts = [c["at"] for c in clips(doc, lane=0)]
            for t in starts:
                self.assertAlmostEqual(t * 2, round(t * 2), delta=0.04)
            self.assertTrue(any(abs(t - 4.0) < 0.02 for t in starts), starts)

    def test_beat_pulse_peaks_on_each_beat(self) -> None:
        with project() as doc:
            call_op(doc, "motion.beat_pulse", {"target": "@0", "times": [1, 2, 3], "scale": 1.1})
            el = clips(doc, lane=0)[0]["el"]
            start = secs(el.attrib["start"])
            peaks = [round(t - start, 2) for t, v in curve(el, "scale") if v[0] > 1.09]
            self.assertEqual(peaks, [1, 2, 3])


class Speed(unittest.TestCase):
    def test_velocity_keeps_the_length_and_slows_at_the_hit(self) -> None:
        with project() as doc:
            before = clips(doc, lane=0)[0]
            call_op(doc, "speed.velocity", {"target": "@0", "fast": 2, "slow": 0.4, "slow_at": 0.5})
            after = clips(doc, lane=0)[0]
            self.assertAlmostEqual(before["end"], after["end"], places=1)
            pts = [(secs(t.attrib["time"]), secs(t.attrib["value"])) for t in after["el"].find("timeMap")]
            rates = [(b[1] - a[1]) / (b[0] - a[0]) for a, b in zip(pts, pts[1:])]
            self.assertLess(min(rates), 0.6)
            self.assertGreater(max(rates), 1.5)


class Voice(unittest.TestCase):
    def test_voice_chain_reaches_voice_only_and_does_not_stack(self) -> None:
        with project(clips=2) as doc:
            call_op(doc, "audio.music_add", {"audio": "/tmp/music.mp3"})
            for _ in range(2):
                call_op(doc, "audio.voice", {"db": 4, "effects": ["limiter"]})
            for c in clips(doc, lane=0):
                self.assertEqual(len(c["el"].findall("filter-audio")), 1)
                self.assertEqual(c["el"].find("adjust-volume").attrib["amount"], "4dB")
            music = [c for c in clips(doc) if c["el"].attrib.get("audioRole", "").startswith("music")][0]
            self.assertIsNone(music["el"].find("filter-audio"))


if __name__ == "__main__":
    unittest.main()

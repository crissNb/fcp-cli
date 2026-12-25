"""Storyboards: a voiceover plus a list of beats becomes a finished timeline."""

from __future__ import annotations

import json
from pathlib import Path
import tempfile
import unittest

from helpers import SOUND, keyframes, project, secs

from fcp_cli import profiles
from fcp_cli.core.errors import FcpCliError
from fcp_cli.core.selectors import collect_clips
from fcp_cli.ops.story_ops import build_story, plan_story

WORDS = [
    {"word": w, "start": s, "end": e}
    for w, s, e in [
        ("Uh", 0.0, 0.3), ("Making", 1.0, 1.3), ("a", 1.3, 1.4), ("game", 1.4, 1.8), ("is", 1.8, 1.9), ("hard.", 1.9, 2.4),
        ("So", 4.0, 4.2), ("I", 4.2, 4.3), ("made", 4.3, 4.6), ("a", 4.6, 4.7), ("monster.", 4.7, 5.4),
        ("It", 7.0, 7.2), ("was", 7.2, 7.4), ("terrible.", 7.4, 8.2),
    ]
]


def story(*beats: dict, **extra: object) -> dict:
    return {"voice": "/tmp/voice.wav", "words": WORDS, "beats": list(beats), **extra}


class Planning(unittest.TestCase):
    def test_text_that_leaves_too_soon_is_pointed_out(self) -> None:
        beats = [{"say": "Making a game is hard", "show": "/tmp/a.mov", "text": {"text": "(it is)", "on": "hard"}}, {"say": "it was terrible", "show": "/tmp/b.mov"}]
        self.assertIn("'(it is)'", " ".join(plan_story(story(*beats), pad=0)["notes"]))
        beats[0]["text"]["on"] = "game"
        self.assertEqual(plan_story(story(*beats), pad=0)["notes"], [])

    def test_beats_are_found_by_what_is_said(self) -> None:
        plan = plan_story(story({"say": "Making a game is hard"}, {"say": "it was terrible"}), pad=0)
        self.assertEqual([(b["in"], b["out"]) for b in plan["beats"]], [(1.0, 2.4), (7.0, 8.2)])
        self.assertAlmostEqual(plan["beats"][1]["at"], 1.4)

    def test_a_beat_can_give_times_instead(self) -> None:
        plan = plan_story({"voice": "/tmp/voice.wav", "beats": [{"in": 1, "out": 3}, {"in": 5, "out": 6}]}, pad=0)
        self.assertEqual(plan["duration"], 3)

    def test_a_pause_beat_has_no_voice(self) -> None:
        plan = plan_story(story({"say": "made a monster"}, {"pause": 1.5}, {"say": "it was terrible"}), pad=0)
        self.assertAlmostEqual(plan["beats"][2]["at"] - plan["beats"][1]["at"], 1.5)

    def test_every_mistake_is_reported_at_once(self) -> None:
        with self.assertRaises(FcpCliError) as got:
            plan_story(story(
                {"say": "words that were never spoken"},
                {"say": "hard", "do": [{"op": "titel.add", "text": "x"}]},
                {"say": "it was terrible", "shwo": "a.png"},
            ))
        self.assertEqual([p["beat"] for p in got.exception.details["problems"]], [0, 1, 2])
        self.assertIn("title.add", json.dumps(got.exception.details))

    def test_a_beat_out_of_order_says_where_its_words_are(self) -> None:
        with self.assertRaises(FcpCliError) as got:
            plan_story(story({"say": "it was terrible"}, {"say": "making a game is hard"}))
        self.assertIn("at 1.0s", got.exception.hint)

    def test_the_last_take_is_used_and_noted(self) -> None:
        words = [{"word": w, "start": i * 0.5, "end": i * 0.5 + 0.4} for i, w in enumerate("this is fine no this is fine okay".split())]
        plan = plan_story({"voice": "/tmp/v.wav", "words": words, "beats": [{"say": "this is fine"}]}, pad=0)
        self.assertEqual(plan["beats"][0]["in"], 2.0)
        self.assertIn("2 times", plan["notes"][0])

    def test_long_pauses_inside_a_beat_are_cut(self) -> None:
        plan = plan_story(story({"say": "Making a game is hard. So I made a monster."}), pad=0)
        self.assertAlmostEqual(plan["duration"], 1.4 + 1.4)

    def test_missing_media_is_reported_before_building(self) -> None:
        with tempfile.TemporaryDirectory() as tmp, self.assertRaises(FcpCliError) as got:
            plan_story(story({"say": "hard", "show": "nope.png"}), folder=Path(tmp), check_files=True)
        self.assertIn("nope.png", json.dumps(got.exception.details))


class Building(unittest.TestCase):
    def build(self, doc: object, data: dict) -> dict:
        return build_story(doc, data, pad=0)

    def test_voice_runs_down_the_main_storyline_with_silence_removed(self) -> None:
        with project(clips=0) as doc:
            self.build(doc, story({"say": "Making a game is hard"}, {"say": "it was terrible"}))
            main = [c for c in collect_clips(doc.sequence) if c.lane == 0]
            self.assertEqual([c.element.attrib["start"] for c in main], ["1s", "7s"])

    def test_a_picture_covers_its_beat_and_the_ones_that_continue_it(self) -> None:
        with project(clips=0) as doc:
            self.build(doc, story(
                {"say": "Making a game is hard", "show": "/tmp/a.png"},
                {"say": "So I made a monster"},
                {"say": "it was terrible", "show": "/tmp/b.png"},
            ))
            shown = [c for c in collect_clips(doc.sequence) if c.lane == 1]
            self.assertAlmostEqual(shown[0].duration.to_seconds(), 1.4 + 1.4, places=1)
            self.assertAlmostEqual(shown[1].timeline_offset.to_seconds(), 2.8, places=1)

    def test_actions_start_on_a_spoken_word(self) -> None:
        with project(clips=0) as doc:
            self.build(doc, story({"say": "So I made a monster", "do": [{"op": "sfx.add", "sfx": SOUND, "on": "monster"}]}))
            hit = [c for c in collect_clips(doc.sequence) if c.lane < 0][0]
            self.assertAlmostEqual(hit.timeline_offset.to_seconds(), 0.7, places=2)

    def test_actions_can_change_the_picture_of_their_beat(self) -> None:
        with project(clips=0) as doc:
            self.build(doc, story({"say": "hard", "show": "/tmp/a.png", "do": [{"op": "motion.zoom_to", "target": "$show", "focus": [0.7, 0.3]}]}))
            pic = [c for c in collect_clips(doc.sequence) if c.lane == 1][0]
            self.assertIsNotNone(pic.element.find("adjust-transform/param"))

    def test_music_sits_under_the_whole_story_unless_told_otherwise(self) -> None:
        with project(clips=0) as doc:
            self.build(doc, story(
                {"say": "Making a game is hard"}, {"say": "it was terrible"},
                music=[{"file": "/tmp/a.mp3"}, {"file": "/tmp/b.mp3", "from_beat": 1}],
            ))
            songs = [c for c in collect_clips(doc.sequence) if c.element.attrib.get("audioRole", "").startswith("music")]
            self.assertEqual([round(s.timeline_offset.to_seconds(), 1) for s in songs], [0, 1.4])
            self.assertAlmostEqual(songs[0].duration.to_seconds(), 1.4, places=1)

    def test_fast_talk_shortens_the_beat_and_moves_the_next_one(self) -> None:
        with project(clips=0) as doc:
            res = self.build(doc, story({"say": "Making a game is hard", "fast_talk": 2}, {"say": "it was terrible", "show": "/tmp/b.png"}))
            self.assertAlmostEqual(res["duration"], 0.7 + 1.2, places=1)
            pic = [c for c in collect_clips(doc.sequence) if c.lane == 1][0]
            self.assertAlmostEqual(pic.timeline_offset.to_seconds(), 0.7, places=1)

    def test_a_failed_step_leaves_the_project_untouched(self) -> None:
        with project(clips=1) as doc, self.assertRaises(FcpCliError) as got:
            self.build(doc, story({"say": "hard", "do": [{"op": "sfx.add", "sfx": "zzqqxx"}]}))
        self.assertEqual(got.exception.details["beat"], 0)
        self.assertEqual(len(collect_clips(doc.sequence)), 1)

    def test_a_second_story_continues_after_the_first(self) -> None:
        with project(clips=0) as doc:
            self.build(doc, story({"say": "Making a game is hard", "show": "/tmp/a.png"}))
            res = self.build(doc, story({"say": "it was terrible", "show": "/tmp/b.png"}))
            self.assertAlmostEqual(res["starts_at"], 1.4)
            pics = [c for c in collect_clips(doc.sequence) if c.lane == 1]
            self.assertAlmostEqual(pics[1].timeline_offset.to_seconds(), 1.4, places=2)

    def test_the_result_is_a_valid_project(self) -> None:
        with project(clips=0) as doc:
            self.build(doc, story(
                {"say": "Making a game is hard", "show": {"op": "clip.card", "media": "/tmp/a.png"}, "text": {"text": "pain", "on": "hard"}},
                {"pause": 1, "do": [{"op": "generator.solid", "color": "black", "duration": 1}]},
                {"say": "So I made a monster", "chapter": "Part 1", "subtitle": "The monster", "show": "/tmp/m.mov",
                 "do": [{"op": "callout.add", "point": [0.5, 0.5], "on": "monster", "duration": 0.5, "sfx": SOUND},
                        {"op": "gag.smash_zoom", "on": "monster", "sfx": None}]},
                music=["/tmp/a.mp3"], captions="hormozi",
            ))
            result = doc.save(validate=True)
            self.assertTrue(result.valid, result.to_dict())

    def test_pauses_and_quiet_music_are_not_warned_about(self) -> None:
        with project(clips=0) as doc:
            self.build(doc, story({"say": "Making a game is hard", "show": "/tmp/a.png"}, {"pause": 1}, music=[{"file": "/tmp/a.mp3", "volume_db": -23}]))
            self.assertEqual([i.code for i in doc.save(validate=True).issues if i.code in ("timeline_gap", "unducked_music")], [])

    def test_loud_music_under_speech_is_warned_about(self) -> None:
        with project(clips=0) as doc:
            self.build(doc, story({"say": "Making a game is hard", "show": "/tmp/a.png"}, music=[{"file": "/tmp/a.mp3", "volume_db": -4}]))
            self.assertIn("unducked_music", [i.code for i in doc.save(validate=True).issues])

    def test_words_build_up_as_they_are_spoken(self) -> None:
        with project(clips=0) as doc:
            self.build(doc, story({"say": "So I made a monster", "text": {"op": "title.build", "text": "made a MONSTER!", "on": "made"}}))
            steps = [(c.element.find("text")[0].text, round(c.timeline_offset.to_seconds(), 2)) for c in collect_clips(doc.sequence) if c.element.tag == "title"]
        self.assertEqual([t for t, _ in steps], ["made", "made a", "made a MONSTER!"])
        said = {w["word"].strip(".").lower(): w["start"] for w in WORDS if w["start"] > 2}
        for (_, at), word in zip(steps, ("made", "a", "monster")):
            self.assertAlmostEqual(at, said[word] - said["so"], places=1)

    def test_the_profile_sets_pacing_and_captions(self) -> None:
        prof = profiles.Profile("t", {**profiles.active().data, "story": {"pad": 0, "max_pause": 5, "captions": "minimal"}})
        with profiles.use(prof):
            plan = plan_story(story({"say": "Making a game is hard. So I made a monster."}))
            self.assertEqual(plan["captions"], "minimal")
            self.assertGreater(plan["duration"], 2.8)  # the long pause stayed
            self.assertIsNone(plan_story(story({"say": "hard"}, captions=None))["captions"])

    def test_an_effect_on_a_carried_picture_starts_with_its_own_beat(self) -> None:
        with project(clips=0) as doc:
            self.build(doc, story({"say": "Making a game is hard", "show": "/tmp/a.mov"}, {"pause": 1, "do": [{"op": "gag.smash_zoom", "sfx": None}]}))
            el = next(c.element for c in collect_clips(doc.sequence) if c.lane == 1)
            first = keyframes(el, "adjust-transform", "scale")[0][0]
            self.assertAlmostEqual(first - secs(el.attrib["start"]), 1.4, delta=0.05)

    def test_effects_after_a_partial_look_find_the_right_piece(self) -> None:
        with project(clips=0) as doc:
            self.build(doc, story({"say": "Making a game is hard", "show": "/tmp/a.mov", "do": [
                {"op": "look.apply", "look": "noir", "on": "a"}, {"op": "motion.zoom_punch", "on": "hard"},
            ]}))
            pieces = [c for c in collect_clips(doc.sequence) if c.lane == 1]
            punched = [c for c in pieces if keyframes(c.element, "adjust-transform", "scale")]
            self.assertEqual(len(pieces), 2)
            self.assertEqual(punched, [pieces[1]])

    def test_a_look_covers_a_new_picture_but_only_the_rest_of_a_carried_one(self) -> None:
        with project(clips=0) as doc:
            self.build(doc, story({"say": "Making a game is hard", "show": "/tmp/a.mov", "do": [{"op": "look.apply", "look": "noir"}]}))
            self.assertEqual(len([c for c in collect_clips(doc.sequence) if c.lane == 1]), 1)

    def test_text_leaves_with_its_picture(self) -> None:
        with project(clips=0) as doc:
            self.build(doc, story(
                {"say": "Making a game is hard", "show": "/tmp/a.png", "text": {"text": "a very long remark about all of this", "on": "game"}},
                {"say": "it was terrible", "show": "/tmp/b.png"},
            ))
            title = next(c for c in collect_clips(doc.sequence) if c.element.tag == "title")
            self.assertLessEqual((title.timeline_offset + title.duration).to_seconds(), 1.42)

    def test_late_text_still_stays_long_enough_to_read(self) -> None:
        with project(clips=0) as doc:
            self.build(doc, story({"say": "Making a game is hard", "show": "/tmp/a.png", "text": {"text": "ow", "on": 1.3}}, {"say": "it was terrible", "show": "/tmp/b.png"}))
            title = next(c for c in collect_clips(doc.sequence) if c.element.tag == "title")
            self.assertGreaterEqual(title.duration.to_seconds(), 0.7)

    def test_a_beat_can_cut_the_music_for_a_punchline(self) -> None:
        with project(clips=0) as doc:
            self.build(doc, story({"say": "Making a game is hard"}, {"pause": 1, "do": [{"op": "audio.drop", "duration": 1}]}, music=["/tmp/a.mp3"]))
            song = next(c.element for c in collect_clips(doc.sequence) if c.element.attrib.get("audioRole", "").startswith("music"))
            self.assertTrue(any(v[0] <= -90 for _, v in keyframes(song, "adjust-volume", "amount")))

    def test_chapter_makes_room_for_its_card(self) -> None:
        with project(clips=0) as doc:
            res = self.build(doc, story({"say": "hard"}, {"say": "it was terrible", "chapter": "Part 2"}))
            self.assertGreater(res["duration"], 0.5 + 1.2 + 1)
            self.assertEqual(len(list(doc.sequence.iter("chapter-marker"))), 1)

    def test_captions_follow_the_cut_voice(self) -> None:
        with project(clips=0) as doc:
            self.build(doc, story({"say": "Making a game is hard"}, {"say": "it was terrible"}, captions="viral-bold"))
            caps = [c for c in collect_clips(doc.sequence) if c.name.startswith("Cap:")]
            terrible = next(c for c in caps if "terrible" in c.name)
            self.assertAlmostEqual(terrible.timeline_offset.to_seconds(), 1.4 + 0.4, places=1)


if __name__ == "__main__":
    unittest.main()

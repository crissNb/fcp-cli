"""Sound levels measured from real files, not read from the volume setting."""

from __future__ import annotations

from array import array
import math
from pathlib import Path
import shutil
import tempfile
import unittest
import wave

from fcp_cli import profiles
from fcp_cli.core.document import FCPDocument
from fcp_cli.ops.level_ops import level_report
from fcp_cli.ops.audio_ops import set_volume
from fcp_cli.ops.registry import call_op
from fcp_cli.ops.timeline_ops import add_clip

RATE = 16000


def tone(path: Path, seconds: float, db: float, *, hz: float = 440, silent: tuple[float, float] | None = None) -> str:
    """A sine wave at ``db`` RMS, with an optional silent stretch."""
    peak = 10 ** (db / 20) * math.sqrt(2) * 32767
    data = array("h", (
        0 if silent and silent[0] <= n / RATE < silent[1] else int(peak * math.sin(2 * math.pi * hz * n / RATE))
        for n in range(int(seconds * RATE))
    ))
    with wave.open(str(path), "wb") as out:
        out.setnchannels(1)
        out.setsampwidth(2)
        out.setframerate(RATE)
        out.writeframes(data.tobytes())
    return str(path)


@unittest.skipUnless(shutil.which("ffmpeg") and shutil.which("ffprobe"), "needs ffmpeg")
class WithSound(unittest.TestCase):
    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self._tmp.cleanup)
        self.dir = Path(self._tmp.name)
        self.doc = FCPDocument.create(self.dir / "p.fcpxml", project_name="Test", fps=60)
        self.voice = add_clip(self.doc, tone(self.dir / "voice.wav", 10, -16, silent=(4, 6)))["id"]

    def codes(self, report: dict) -> list[str]:
        return [i["code"] for i in report["issues"]]


class Report(WithSound):
    def test_a_loud_sound_over_speech_is_found_with_its_time_and_clip(self) -> None:
        hit = call_op(self.doc, "sfx.add", {"sfx": tone(self.dir / "hit.wav", 1, -10), "at": 2, "volume_db": 0}).value["id"]
        report = level_report(self.doc)
        self.assertFalse(report["passed"])
        self.assertEqual(self.codes(report), ["speech_covered"])
        issue = report["issues"][0]
        self.assertEqual(issue["id"], hit)
        self.assertAlmostEqual(issue["at"], 2, delta=0.11)
        self.assertAlmostEqual(issue["duration"], 1, delta=0.21)
        self.assertAlmostEqual(issue["margin_db"], -6, delta=0.6)

    def test_the_suggested_volume_solves_it(self) -> None:
        hit = call_op(self.doc, "sfx.add", {"sfx": tone(self.dir / "hit.wav", 1, -10), "at": 2, "volume_db": 0}).value["id"]
        issue = level_report(self.doc)["issues"][0]
        set_volume(self.doc, f"id:{hit}", db=issue["suggested_db"])
        self.assertTrue(level_report(self.doc)["passed"])

    def test_the_same_sound_in_a_pause_is_fine(self) -> None:
        call_op(self.doc, "sfx.add", {"sfx": tone(self.dir / "hit.wav", 1, -10), "at": 4.5, "volume_db": 0})
        self.assertTrue(level_report(self.doc)["passed"])

    def test_the_level_of_the_file_counts_not_only_the_setting(self) -> None:
        loud, quiet = tone(self.dir / "loud.wav", 10, -6), tone(self.dir / "quiet.wav", 10, -46)
        for file, code in ((loud, "speech_covered"), (quiet, "music_inaudible")):
            with self.subTest(file=file):
                song = call_op(self.doc, "audio.music_add", {"audio": file, "volume_db": -8, "fade_in": 0, "fade_out": 0}).value["id"]
                report = level_report(self.doc)
                self.assertEqual(self.codes(report), [code])
                if file == loud:  # one entry for the clip, with both sentences it covers
                    self.assertEqual([round(at) for at, _ in report["issues"][0]["places"]], [0, 6])
                call_op(self.doc, "clip.remove", {"target": f"id:{song}"})

    def test_fades_and_silenced_clips_count(self) -> None:
        song = call_op(self.doc, "audio.music_add", {"audio": tone(self.dir / "m.wav", 10, -10), "volume_db": 0, "fade_in": 0, "fade_out": 0}).value["id"]
        self.assertFalse(level_report(self.doc)["passed"])
        set_volume(self.doc, f"id:{song}", keyframes=[(0, -96), (10, -96)])
        self.assertTrue(level_report(self.doc)["passed"])

    def test_measures_music_under_speech_and_uses_the_profiles_target(self) -> None:
        call_op(self.doc, "audio.music_add", {"audio": tone(self.dir / "m.wav", 10, -26), "volume_db": 0, "fade_in": 0, "fade_out": 0})
        report = level_report(self.doc)
        self.assertAlmostEqual(report["measured"]["speech_db"], -16, delta=0.5)
        self.assertAlmostEqual(report["measured"]["music_under_speech_db"], 10, delta=0.5)
        base = profiles.load_profile("base")
        with profiles.use(profiles.Profile("test", {**base.data, "targets": {"music_under_speech_db": [14, 24]}})):
            self.assertEqual(self.codes(level_report(self.doc)), ["music_under_speech"])

    def test_a_sound_that_runs_on_under_speech_needs_more_room_than_a_hit(self) -> None:
        base = profiles.load_profile("base")
        strict = profiles.Profile("test", {**base.data, "targets": {"effects_under_speech_db": [24, 60]}})
        for seconds, at, codes in ((2, 1, ["effect_under_speech"]), (0.4, 1, []), (1.8, 4.1, [])):  # long, short, in the pause
            with self.subTest(seconds=seconds, at=at):
                noise = call_op(self.doc, "sfx.add", {"sfx": tone(self.dir / f"n{seconds}.wav", seconds, -26), "at": at, "volume_db": 0}).value["id"]
                self.assertEqual(self.codes(level_report(self.doc)), [])
                with profiles.use(strict):
                    issues = level_report(self.doc)["issues"]
                    self.assertEqual([i["code"] for i in issues], codes)
                    for issue in issues:  # the suggestion is enough
                        set_volume(self.doc, f"id:{noise}", db=issue["suggested_db"])
                        self.assertEqual(self.codes(level_report(self.doc)), [])
                call_op(self.doc, "clip.remove", {"target": f"id:{noise}"})

    def test_retimed_sound_is_read_at_the_right_place(self) -> None:
        # Twice as fast, the silent part of the voice is at 2-3 s instead of 4-6 s.
        call_op(self.doc, "speed.set", {"target": f"id:{self.voice}", "rate": 2})
        call_op(self.doc, "sfx.add", {"sfx": tone(self.dir / "hit.wav", 0.8, -10), "at": 2.1, "volume_db": 0})
        self.assertTrue(level_report(self.doc)["passed"])

    def test_missing_files_are_named_instead_of_guessed(self) -> None:
        file = tone(self.dir / "hit.wav", 1, -10)
        call_op(self.doc, "sfx.add", {"sfx": file, "at": 2, "volume_db": 0})
        Path(file).unlink()
        self.assertEqual(level_report(self.doc)["not_measured"], ["hit"])


class DroppedInByHand(WithSound):
    def test_quiet_music_with_the_role_dialogue_is_measured_as_music(self) -> None:
        call_op(self.doc, "clip.overlay", {"media": tone(self.dir / "m.wav", 10, -16), "at": 0, "audio_role": "dialogue", "volume_db": -20})
        report = level_report(self.doc)
        self.assertAlmostEqual(report["measured"]["music_under_speech_db"], 20, delta=0.5)

    def test_a_style_may_ask_for_very_quiet_music(self) -> None:
        call_op(self.doc, "audio.music_add", {"audio": tone(self.dir / "m.wav", 10, -51), "volume_db": 0, "fade_in": 0, "fade_out": 0})
        self.assertEqual(self.codes(level_report(self.doc)), ["music_inaudible"])
        base = profiles.load_profile("base")
        with profiles.use(profiles.Profile("test", {**base.data, "targets": {"music_under_speech_db": [22, 38]}})):
            self.assertEqual(self.codes(level_report(self.doc)), [])


class MusicLoudness(WithSound):
    def test_loudness_sets_the_volume_from_the_file(self) -> None:
        for db in (-10, -30):
            with self.subTest(db=db):
                file = tone(self.dir / f"song{db}.wav", 10, db, hz=1000)
                res = call_op(self.doc, "audio.music_add", {"audio": file, "loudness": -34}).value
                # A 1 kHz tone at -10 dB RMS is about -10 LUFS.
                self.assertAlmostEqual(res["volume_db"], -34 - db, delta=1)

    def test_only_the_used_part_is_measured(self) -> None:
        file = tone(self.dir / "late.wav", 10, -10, hz=1000, silent=(0, 6))
        a = call_op(self.doc, "audio.music_add", {"audio": file, "loudness": -30, "in": 6.5, "duration": 3}).value["volume_db"]
        self.assertAlmostEqual(a, -20, delta=1)

    def test_a_given_volume_beats_the_profiles_loudness_and_the_other_way_round(self) -> None:
        file = tone(self.dir / "song.wav", 10, -10, hz=1000)
        base = profiles.load_profile("base")
        for mine, given, want in (({"loudness": -34}, {"volume_db": -5}, -5), ({"volume_db": -5}, {"loudness": -34}, -24)):
            prof = profiles.Profile("test", {**base.data, "defaults": {"audio.music_add": mine}})
            with self.subTest(given=given), profiles.use(prof):
                res = call_op(self.doc, "audio.music_add", {"audio": file, **given}).value
                self.assertAlmostEqual(res["volume_db"], want, delta=1)

    def test_a_silent_part_is_a_mistake(self) -> None:
        file = tone(self.dir / "late.wav", 10, -10, silent=(0, 6))
        with self.assertRaisesRegex(ValueError, "silent"):
            call_op(self.doc, "audio.music_add", {"audio": file, "loudness": -30, "duration": 3})

    def test_both_at_once_is_a_mistake(self) -> None:
        with self.assertRaisesRegex(ValueError, "loudness"):
            call_op(self.doc, "audio.music_add", {"audio": tone(self.dir / "s.wav", 2, -10), "loudness": -30, "volume_db": -5})


if __name__ == "__main__":
    unittest.main()

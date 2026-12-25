"""Unit tests for RationalTime and format helpers."""

from __future__ import annotations

from fractions import Fraction
import unittest

from fcp_cli.core.formats import resolve_format, sequence_audio_rate, asset_audio_rate
from fcp_cli.core.timecode import RationalTime


class TestRationalTime(unittest.TestCase):
    def test_parse_variants(self) -> None:
        self.assertEqual(RationalTime.parse("0s").to_fcpxml(), "0s")
        self.assertEqual(RationalTime.parse("5s").to_fcpxml(), "5s")
        self.assertEqual(RationalTime.parse("12.5s").to_fcpxml(), "25/2s")
        self.assertEqual(RationalTime.parse("1001/30000s").value, Fraction(1001, 30000))
        self.assertEqual(RationalTime.parse("00:01:05.5").to_seconds(), 65.5)
        self.assertEqual(RationalTime.parse("01:02:03").to_seconds(), 3723.0)
        self.assertEqual(RationalTime.parse("500ms").to_seconds(), 0.5)
        self.assertEqual(RationalTime.parse("2m").to_seconds(), 120.0)
        self.assertEqual(RationalTime.parse("30f", fps=30).to_seconds(), 1.0)
        self.assertEqual(RationalTime.parse("00:00:02:15", fps=30).to_seconds(), 2.5)

    def test_frame_snapping(self) -> None:
        fd60 = RationalTime(Fraction(100, 6000))
        snapped = RationalTime.parse("1.007s").snap_to_frame(fd60)
        self.assertEqual(snapped.to_fcpxml(), "1s")
        snapped2 = RationalTime.parse("1.016s").snap_to_frame(fd60)
        self.assertEqual(snapped2.value, Fraction(61, 60))

    def test_arithmetic_and_timecode(self) -> None:
        a = RationalTime.parse("2s")
        b = RationalTime.parse("3.5s")
        self.assertEqual((a + b).to_seconds(), 5.5)
        self.assertEqual((b - a).to_seconds(), 1.5)
        self.assertEqual(RationalTime.parse("65.5s").to_timecode(30), "00:01:05:15")


class TestFormats(unittest.TestCase):
    def test_presets(self) -> None:
        f = resolve_format("1080p", fps=60)
        self.assertEqual((f.width, f.height), (1920, 1080))
        self.assertEqual(f.name, "FFVideoFormat1080p60")
        self.assertEqual(f.frame_duration.to_fcpxml(), "1/60s")

        v = resolve_format("shorts", fps=29.97)
        self.assertEqual((v.width, v.height), (1080, 1920))
        self.assertEqual(v.frame_duration.to_fcpxml(), "1001/30000s")

        c = resolve_format("1600x900", fps=24)
        self.assertEqual((c.width, c.height), (1600, 900))

    def test_audio_rates(self) -> None:
        self.assertEqual(sequence_audio_rate(48000), "48k")
        self.assertEqual(sequence_audio_rate("44100"), "44.1k")
        self.assertEqual(sequence_audio_rate("48k"), "48k")
        self.assertEqual(asset_audio_rate("48k"), "48000")
        self.assertEqual(asset_audio_rate(44100), "44100")


if __name__ == "__main__":
    unittest.main()

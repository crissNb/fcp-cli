"""Tests for FCP catalog discovery across built-in templates, FxPlugs, AudioUnits, bundles, and SFX."""

from __future__ import annotations

import unittest

from fcp_cli.catalog.registry import CatalogRegistry


class TestCatalogScanner(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        cls.reg = CatalogRegistry()

    def test_video_effects_and_transitions(self) -> None:
        vfx = self.reg.list_items("video")
        self.assertGreater(len(vfx), 50)
        gauss = self.reg.resolve("video", "gaussian-blur")
        self.assertEqual(gauss.uid, "FxPlug:E472D646-2C92-464E-98A1-91CF8F162AD8")
        hh = self.reg.resolve("video", "handheld")
        self.assertTrue(hh.uid.startswith(".../"))

        dissolve = self.reg.resolve("transition", "cross-dissolve")
        self.assertEqual(dissolve.uid, "FxPlug:4731E73A-8DAC-4113-9A30-AE85B1761265")
        flash = self.reg.resolve("transition", "flash")
        self.assertTrue(flash.uid.endswith(".motr"))

    def test_titles_and_generators(self) -> None:
        titles = self.reg.list_items("title")
        self.assertGreater(len(titles), 50)
        basic = self.reg.resolve("title", "basic")
        self.assertIn("Basic Title.moti", basic.uid)
        solid = self.reg.resolve("generator", "solid")
        self.assertIn("Custom.motn", solid.uid)

        info = self.reg.inspect("title", "basic")
        self.assertIn("template", info)

    def test_audio_units_and_bundles(self) -> None:
        aus = self.reg.list_items("audio")
        self.assertGreaterEqual(len(aus), 30)
        comp = self.reg.resolve("audio", "compressor")
        self.assertTrue(comp.uid.startswith("AudioUnit: 0x"))

        bundles = self.reg.list_items("audio-bundle")
        self.assertGreaterEqual(len(bundles), 35)
        tel = self.reg.resolve_audio_bundle("telephone")
        self.assertIsNotNone(tel)
        self.assertGreaterEqual(len(tel.effects), 1)
        self.assertTrue(tel.effects[0].uid.startswith("AudioUnit: 0x"))

    def test_sfx_search(self) -> None:
        whoosh = self.reg.search_sfx("whoosh", limit=10)
        self.assertGreater(len(whoosh), 0)
        impact = self.reg.search_sfx("impact", limit=10)
        self.assertGreater(len(impact), 0)

    def test_raw_uid_passthrough(self) -> None:
        raw = self.reg.resolve("video", "FxPlug:12345678-0000-0000-0000-000000000000")
        self.assertEqual(raw.source, "raw-uid")


if __name__ == "__main__":
    unittest.main()

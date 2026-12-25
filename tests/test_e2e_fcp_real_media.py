"""End-to-end test using synthetic media generated via ffmpeg."""

from __future__ import annotations

from pathlib import Path
import shutil
import sys
import tempfile
import unittest


@unittest.skipUnless(shutil.which("ffmpeg"), "ffmpeg not installed")
class TestE2ERealMedia(unittest.TestCase):
    def test_build_full_viral_showcase_via_cli(self) -> None:
        examples_dir = str(Path(__file__).resolve().parents[1] / "examples")
        if examples_dir not in sys.path:
            sys.path.insert(0, examples_dir)
        from build_viral_showcase import build_showcase

        with tempfile.TemporaryDirectory() as tmp:
            out_xml = Path(tmp) / "showcase_viral.fcpxml"
            result = build_showcase(out_xml, media_root=Path(tmp) / "media")
            self.assertTrue(result["validation"]["valid"], result["validation"])
            self.assertEqual(result["validation"]["error_count"], 0)
            self.assertGreaterEqual(result["summary"]["spine_count"], 7)
            self.assertGreaterEqual(result["summary"]["anchored_count"], 8)
            self.assertGreaterEqual(result["summary"]["transition_count"], 3)

            # Verify mono voiceover got srcCh="1"
            xml_text = out_xml.read_text(encoding="utf-8")
            self.assertIn('srcCh="1"', xml_text)
            # Verify no broken src= on <asset>
            self.assertIn("<media-rep", xml_text)
            # Verify AudioUnit & bundle FX present
            self.assertIn("AudioUnit: 0x", xml_text)
            self.assertIn("Telephone 2", xml_text)


if __name__ == "__main__":
    unittest.main()

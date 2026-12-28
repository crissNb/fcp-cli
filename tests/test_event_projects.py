"""Tests for multi-project Final Cut Pro Event XML loading and --project CLI selection."""

from __future__ import annotations

from contextlib import redirect_stderr, redirect_stdout
import io
import json
from pathlib import Path
import tempfile
import unittest

from helpers import fake_probe

from fcp_cli.cli import main
from fcp_cli.core.document import FCPDocument
from fcp_cli.core.errors import FcpCliError, NotFoundError

MULTI_PROJECT_EVENT_XML = """<?xml version="1.0" encoding="UTF-8"?>
<!DOCTYPE fcpxml>
<fcpxml version="1.14">
  <resources>
    <format id="r1" name="FFVideoFormat1080p30" frameDuration="100/3000s" width="1920" height="1080" colorSpace="1-1-1 (Rec. 709)"/>
    <format id="r2" name="FFVideoFormat3840x2160p60" frameDuration="100/6000s" width="3840" height="2160" colorSpace="1-1-1 (Rec. 709)"/>
    <asset id="r3" name="clipA" start="0s" duration="20s" hasVideo="1" format="r1" hasAudio="1" audioSources="1" audioChannels="2" audioRate="48000">
      <media-rep kind="original-media" src="file:///tmp/clipA.mov"/>
    </asset>
    <asset id="r4" name="clipB" start="0s" duration="30s" hasVideo="1" format="r2" hasAudio="1" audioSources="1" audioChannels="2" audioRate="48000">
      <media-rep kind="original-media" src="file:///tmp/clipB.mov"/>
    </asset>
  </resources>
  <library colorProcessing="standard">
    <event name="Channel Videos" uid="EVENT-UID-1">
      <asset-clip ref="r3" name="RawClipInEvent" duration="20s"/>
      <project name="Draft v1" uid="PROJ-UID-1">
        <sequence format="r1" duration="5s" tcStart="0s" tcFormat="NDF" audioLayout="stereo" audioRate="48k">
          <spine>
            <asset-clip ref="r3" name="DraftShot" offset="0s" start="0s" duration="5s"/>
          </spine>
        </sequence>
      </project>
      <project name="Final Video" uid="PROJ-UID-2">
        <sequence format="r2" duration="12s" tcStart="0s" tcFormat="NDF" audioLayout="stereo" audioRate="48k">
          <spine>
            <asset-clip ref="r4" name="FinalShot1" offset="0s" start="0s" duration="6s"/>
            <asset-clip ref="r4" name="FinalShot2" offset="6s" start="6s" duration="6s"/>
          </spine>
        </sequence>
      </project>
    </event>
  </library>
</fcpxml>
"""

MEDIA_ONLY_EVENT_XML = """<?xml version="1.0" encoding="UTF-8"?>
<!DOCTYPE fcpxml>
<fcpxml version="1.14">
  <resources>
    <format id="r1" name="FFVideoFormat1080p30" frameDuration="100/3000s" width="1920" height="1080"/>
    <asset id="r2" name="raw" start="0s" duration="10s" hasVideo="1" format="r1">
      <media-rep kind="original-media" src="file:///tmp/raw.mov"/>
    </asset>
  </resources>
  <library>
    <event name="Raw Footage">
      <asset-clip ref="r2" name="raw" duration="10s"/>
    </event>
  </library>
</fcpxml>
"""


def _run(*argv: str) -> tuple[int, str, str]:
    out, err = io.StringIO(), io.StringIO()
    with redirect_stdout(out), redirect_stderr(err), fake_probe():
        code = main(list(argv))
    return code, out.getvalue(), err.getvalue()


class EventProjectsTests(unittest.TestCase):
    def setUp(self) -> None:
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.dir = Path(tmp.name).resolve()
        self.bundle = self.dir / "Channel.fcpxmld"
        self.bundle.mkdir()
        (self.bundle / "Info.fcpxml").write_text(MULTI_PROJECT_EVENT_XML, encoding="utf-8")
        self.media_only = self.dir / "MediaOnly.fcpxml"
        self.media_only.write_text(MEDIA_ONLY_EVENT_XML, encoding="utf-8")

    def test_list_projects_enumerates_all_projects_across_events(self) -> None:
        items = FCPDocument.projects_in(self.bundle)
        self.assertEqual([p["name"] for p in items], ["Draft v1", "Final Video"])
        self.assertEqual(items[0]["event"], "Channel Videos")
        self.assertEqual(items[0]["resolution"], "1920x1080")
        self.assertEqual(items[0]["fps"], 30.0)
        self.assertEqual(items[0]["duration"], 5.0)
        self.assertEqual(items[0]["clip_count"], 1)
        self.assertEqual(items[1]["resolution"], "3840x2160")
        self.assertEqual(items[1]["fps"], 60.0)
        self.assertEqual(items[1]["duration"], 12.0)
        self.assertEqual(items[1]["clip_count"], 2)

    def test_load_selects_project_by_exact_or_unique_substring(self) -> None:
        default_doc = FCPDocument.load(self.bundle)
        self.assertEqual(default_doc.project.attrib["name"], "Draft v1")

        exact = FCPDocument.load(self.bundle, project="Final Video")
        self.assertEqual(exact.project.attrib["name"], "Final Video")
        self.assertEqual(exact.canvas_size, (3840, 2160))
        self.assertEqual(round(exact.fps), 60)

        sub = FCPDocument.load(self.bundle, project="final")
        self.assertEqual(sub.project.attrib["name"], "Final Video")
        self.assertEqual(sub.clone().project.attrib["name"], "Final Video")

        with self.assertRaises(NotFoundError) as missing:
            FCPDocument.load(self.bundle, project="Nonexistent")
        self.assertEqual(missing.exception.code, "project_not_found")
        self.assertIn("Final Video", missing.exception.hint or "")

        with self.assertRaises(NotFoundError) as ambiguous:
            FCPDocument.load(self.bundle, project="v")
        self.assertEqual(ambiguous.exception.code, "project_not_found")
        self.assertIn("Draft v1", ambiguous.exception.hint or "")
        self.assertIn("Final Video", ambiguous.exception.hint or "")

    def test_media_only_event_raises_structured_no_project_error(self) -> None:
        self.assertEqual(FCPDocument.projects_in(self.media_only), [])
        doc = FCPDocument.load(self.media_only)
        with self.assertRaises(FcpCliError) as ctx:
            _ = doc.project
        self.assertEqual(ctx.exception.code, "no_project")
        self.assertIn("Export", ctx.exception.hint or "")

        code, _, err = _run("--json", "project", "info", str(self.media_only))
        self.assertNotEqual(code, 0)
        self.assertEqual(json.loads(err)["error"]["code"], "no_project")

    def test_cli_project_flag_works_on_info_check_and_preview(self) -> None:
        code, out, err = _run("--json", "project", "info", str(self.bundle), "--project", "Final Video")
        self.assertEqual(code, 0, err)
        info = json.loads(out)
        self.assertEqual(info["project"], "Final Video")
        self.assertEqual(info["resolution"], "3840x2160")
        self.assertEqual([c["name"] for c in info["clips"]], ["FinalShot1", "FinalShot2"])

        code, out, err = _run("--json", "project", "check", str(self.bundle), "--project", "Final Video")
        self.assertEqual(code, 0, err)
        self.assertEqual(json.loads(out)["measured"]["duration"], 12.0)

        sheet = str(self.dir / "final.jpg")
        code, out, err = _run("--json", "project", "preview", str(self.bundle), "--project", "Final Video", "--count", "2", "-o", sheet)
        self.assertEqual(code, 0, err)
        self.assertEqual([t["at"] for t in json.loads(out)["tiles"]], [3.0, 9.0])
        self.assertTrue(Path(sheet).is_file())

    def test_selected_project_without_sequence_raises_no_project_instead_of_falling_through(self) -> None:
        xml = self.dir / "missing_seq.fcpxml"
        xml.write_text(
            """<?xml version="1.0" encoding="UTF-8"?>
<!DOCTYPE fcpxml>
<fcpxml version="1.14">
  <resources>
    <format id="r1" name="FFVideoFormat1080p30" frameDuration="100/3000s" width="1920" height="1080"/>
  </resources>
  <library>
    <event name="Ev">
      <project name="Good">
        <sequence format="r1" duration="5s"><spine/></sequence>
      </project>
      <project name="Broken"/>
    </event>
  </library>
</fcpxml>
""",
            encoding="utf-8",
        )
        doc = FCPDocument.load(xml, project="Broken")
        with self.assertRaises(FcpCliError) as ctx:
            _ = doc.sequence
        self.assertEqual(ctx.exception.code, "no_project")


if __name__ == "__main__":
    unittest.main()

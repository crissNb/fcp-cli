"""Tests for fcp-cli profile analyze across events, projects, bundles, and offline media."""

from __future__ import annotations

from contextlib import redirect_stderr, redirect_stdout
import io
import json
from pathlib import Path
import tempfile
import unittest
from urllib.parse import quote

from fcp_cli.cli import main
from fcp_cli.ops.audit_ops import MEASURES
from fcp_cli.ops.profile_analyze_ops import analyze_inputs, describe_analysis


def _run(*argv: str) -> tuple[int, str, str]:
    out, err = io.StringIO(), io.StringIO()
    with redirect_stdout(out), redirect_stderr(err):
        code = main(list(argv))
    return code, out.getvalue(), err.getvalue()


def _build_event_xml(
    *,
    vo_uri: str = "file:///nonexistent/voice.wav",
    song_uri: str = "file:///nonexistent/song.mp3",
    sfx_uri: str = "file:///nonexistent/pop.wav",
    img_uri: str = "file:///nonexistent/card.png",
    extra_assets: str = "",
) -> str:
    return f"""<?xml version="1.0" encoding="UTF-8"?>
<!DOCTYPE fcpxml>
<fcpxml version="1.14">
  <resources>
    <format id="r1" name="FFVideoFormat1080p60" frameDuration="100/6000s" width="1920" height="1080" colorSpace="1-1-1 (Rec. 709)"/>
    <format id="r_still" name="FFVideoFormatRateUndefined" width="1920" height="1080" colorSpace="1-1-1 (Rec. 709)"/>
    <effect id="ef_title" name="Basic Title" uid=".../Titles.localized/Bumper:Opener.localized/Basic Title.localized/Basic Title.moti"/>
    <effect id="ef_bw" name="Black &amp; White" uid="FFBlackAndWhite"/>
    <effect id="ef_tr" name="Cross Dissolve" uid="FFCrossDissolve"/>
    <asset id="r_vo" name="voiceover" start="0s" duration="90s" hasAudio="1" audioSources="1" audioChannels="1" audioRate="48000">
      <media-rep kind="original-media" src="{vo_uri}"/>
    </asset>
    <asset id="r_song" name="bg_song" start="0s" duration="120s" hasAudio="1" audioSources="1" audioChannels="2" audioRate="48000">
      <media-rep kind="original-media" src="{song_uri}"/>
    </asset>
    <asset id="r_sfx" name="Soft Pop" start="0s" duration="1s" hasAudio="1" audioSources="1" audioChannels="2" audioRate="48000">
      <media-rep kind="original-media" src="{sfx_uri}"/>
    </asset>
    <asset id="r_img" name="card" start="0s" duration="0s" hasVideo="1" format="r_still">
      <media-rep kind="original-media" src="{img_uri}"/>
    </asset>
    {extra_assets}
  </resources>
  <library>
    <event name="Devlogs">
      <project name="Scratch" uid="P-SCRATCH">
        <sequence format="r1" duration="2s" tcStart="0s" tcFormat="NDF" audioLayout="stereo" audioRate="48k">
          <spine>
            <asset-clip ref="r_vo" name="test" offset="0s" start="0s" duration="2s" audioRole="dialogue"/>
          </spine>
        </sequence>
      </project>
      <project name="Ep 1" uid="P-EP1">
        <sequence format="r1" duration="60s" tcStart="0s" tcFormat="NDF" audioLayout="stereo" audioRate="48k">
          <spine>
            <asset-clip ref="r_vo" name="vo1" offset="0s" start="0s" duration="30s" audioRole="dialogue">
              <video ref="r_img" name="card1" lane="1" offset="0s" duration="15s">
                <filter-video ref="ef_bw" name="Black &amp; White"/>
              </video>
              <video ref="r_img" name="card2" lane="1" offset="15s" duration="15s"/>
              <title ref="ef_title" name="Heading" lane="2" offset="2s" duration="3s">
                <text><text-style ref="ts1">HELLO WORLD</text-style></text>
                <text-style-def id="ts1">
                  <text-style font="Arial Black" fontSize="84" fontFace="Regular" fontColor="1 1 1 1" strokeColor="0 0 0 1" strokeWidth="-6" alignment="center"/>
                </text-style-def>
                <adjust-transform position="0 -35"/>
              </title>
              <title ref="ef_title" name="Heading 2" lane="2" offset="10s" duration="3s">
                <text><text-style ref="ts2">SECOND LINE</text-style></text>
                <text-style-def id="ts2">
                  <text-style font="Arial Black" fontSize="86" fontFace="Regular" fontColor="1 1 1 1" strokeColor="0 0 0 1" strokeWidth="-6" alignment="center"/>
                </text-style-def>
                <adjust-transform position="0 -36"/>
              </title>
              <asset-clip ref="r_song" name="bg_song" lane="-1" offset="0s" duration="60s" audioRole="music">
                <adjust-volume amount="-22dB"/>
              </asset-clip>
              <asset-clip ref="r_sfx" name="Soft Pop" lane="-2" offset="2s" duration="1s" audioRole="effects">
                <adjust-volume amount="-10dB"/>
              </asset-clip>
              <asset-clip ref="r_sfx" name="Soft Pop" lane="-2" offset="15s" duration="1s" audioRole="effects">
                <adjust-volume amount="-10dB"/>
              </asset-clip>
            </asset-clip>
            <transition name="Cross Dissolve" offset="29.5s" duration="1s">
              <filter-video ref="ef_tr" name="Cross Dissolve"/>
            </transition>
            <asset-clip ref="r_vo" name="vo2" offset="30s" start="30s" duration="30s" audioRole="dialogue">
              <video ref="r_img" name="card3" lane="1" offset="30s" duration="30s"/>
            </asset-clip>
          </spine>
        </sequence>
      </project>
      <project name="Ep 2" uid="P-EP2">
        <sequence format="r1" duration="75s" tcStart="0s" tcFormat="NDF" audioLayout="stereo" audioRate="48k">
          <spine>
            <asset-clip ref="r_vo" name="vo1" offset="0s" start="0s" duration="75s" audioRole="dialogue">
              <video ref="r_img" name="c1" lane="1" offset="0s" duration="25s"/>
              <video ref="r_img" name="c2" lane="1" offset="25s" duration="25s"/>
              <video ref="r_img" name="c3" lane="1" offset="50s" duration="25s"/>
              <asset-clip ref="r_song" name="bg_song" lane="-1" offset="0s" duration="75s" audioRole="music">
                <adjust-volume amount="-20dB"/>
              </asset-clip>
              <asset-clip ref="r_sfx" name="Soft Pop" lane="-2" offset="5s" duration="1s" audioRole="effects">
                <adjust-volume amount="-12dB"/>
              </asset-clip>
            </asset-clip>
          </spine>
        </sequence>
      </project>
    </event>
  </library>
</fcpxml>
"""


class ProfileAnalyzeTests(unittest.TestCase):
    def setUp(self) -> None:
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.dir = Path(tmp.name).resolve()

    def test_fcpbundle_input_returns_export_guidance_without_mutating_bundle(self) -> None:
        bundle = self.dir / "YouTube.fcpbundle"
        proj = bundle / "My Event" / "Episode 1"
        proj.mkdir(parents=True)
        (bundle / "My Event" / "CurrentVersion.fcpevent").write_bytes(b"")
        (proj / "CurrentVersion.fcpevent").write_bytes(b"")

        code, out, err = _run("--json", "profile", "analyze", str(bundle))
        self.assertEqual(code, 0, err)
        data = json.loads(out)
        self.assertEqual(data["kind"], "fcpbundle")
        self.assertTrue(data["needs_xml_export"])
        self.assertIn("File > Export XML", data["how_to_export"])
        events = data["libraries"][0]["events"]
        self.assertEqual(events[0]["name"], "My Event")
        self.assertEqual(events[0]["projects"], ["Episode 1"])

    def test_multi_project_event_analyzes_projects_and_skips_tiny_drafts(self) -> None:
        ev = self.dir / "Devlogs.fcpxmld"
        ev.mkdir()
        (ev / "Info.fcpxml").write_text(_build_event_xml(), encoding="utf-8")

        code, out, err = _run("--json", "profile", "analyze", str(ev))
        self.assertEqual(code, 0, err)
        res = json.loads(out)
        self.assertEqual(res["kind"], "xml")
        self.assertEqual(res["analyzed_count"], 2)
        self.assertEqual([p["name"] for p in res["skipped_projects"]], ["Scratch"])

        suggested = res["suggested"]
        self.assertEqual(suggested["project"]["format"], "1080p")
        self.assertEqual(suggested["project"]["fps"], "60")
        self.assertLessEqual(set(suggested["targets"]), set(MEASURES))
        self.assertEqual(suggested["defaults"]["audio.music_add"]["volume_db"], -21.0)
        self.assertTrue(res["text_styles"])
        self.assertEqual(res["text_styles"][0]["font"], "Arial Black")
        self.assertEqual(res["text_styles"][0]["count"], 2)
        self.assertTrue(any(e["name"] == "Black & White" for e in res["effects"]["video"]))
        self.assertTrue(any(t["name"] == "Cross Dissolve" for t in res["effects"]["transitions"]))
        self.assertTrue(any(s["name"] == "Soft Pop" for s in res["sfx"]))
        self.assertTrue(describe_analysis(res))

        # Single-project filter widens targets by +-30% and adds estimation note
        single = analyze_inputs([ev], projects=["Ep 1"], measure_levels=False)
        self.assertEqual(single["analyzed_count"], 1)
        self.assertTrue(any("1 project" in n.lower() for n in single["notes"]))
        vpm = single["suggested"]["targets"]["visual_changes_per_min"]
        self.assertLess(vpm[0], vpm[1])

    def test_offline_media_degrades_gracefully_without_failing(self) -> None:
        xml = self.dir / "offline.fcpxml"
        xml.write_text(_build_event_xml(), encoding="utf-8")
        res = analyze_inputs([xml], measure_levels=True)
        self.assertEqual(res["analyzed_count"], 2)
        self.assertTrue(any("offline" in n.lower() or "loudness" in n.lower() for n in res["notes"]))

    def test_uri_decoding_unicode_and_bundle_internal_folder_filtering(self) -> None:
        sounds_dir = self.dir / "My Sounds"
        memes_dir = self.dir / "My Memes"
        bundle_media = self.dir / "Show.fcpbundle" / "Devlogs" / "Original Media"
        for d in (sounds_dir, memes_dir, bundle_media):
            d.mkdir(parents=True)
        sfx_file = sounds_dir / "Café Pop.wav"
        meme_file = memes_dir / "dog.png"
        raw_file = bundle_media / "raw.mov"
        for f in (sfx_file, meme_file, raw_file):
            f.write_bytes(b"x")

        extra = (
            f'<asset id="r_raw" name="raw" start="0s" duration="10s" hasVideo="1" format="r1">'
            f'<media-rep kind="original-media" src="file://{quote(str(raw_file))}"/></asset>'
            f'<asset id="r_remote" name="remote" start="0s" duration="10s" hasVideo="1" format="r1">'
            f'<media-rep kind="original-media" src="https://example.com/x.mp4"/></asset>'
        )
        xml = self.dir / "unicode.fcpxml"
        xml.write_text(
            _build_event_xml(
                sfx_uri=f"file://{quote(str(sfx_file))}",
                img_uri=f"file://{quote(str(meme_file))}",
                extra_assets=extra,
            ),
            encoding="utf-8",
        )
        res = analyze_inputs([xml], measure_levels=False)
        assets = res["suggested"]["assets"]
        self.assertIn(str(sounds_dir), assets.get("sfx_dirs", []))
        self.assertIn(str(memes_dir), assets.get("media_dirs", []))
        all_dirs = assets.get("sfx_dirs", []) + assets.get("media_dirs", [])
        self.assertFalse(any(".fcpbundle" in d for d in all_dirs), all_dirs)

    def test_media_only_event_returns_event_assets_and_note_without_crashing(self) -> None:
        memes_dir = self.dir / "Sprites"
        memes_dir.mkdir()
        pic = memes_dir / "hero.png"
        pic.write_bytes(b"x")
        xml = self.dir / "media_only.fcpxml"
        xml.write_text(
            f"""<?xml version="1.0" encoding="UTF-8"?>
<!DOCTYPE fcpxml>
<fcpxml version="1.14">
  <resources>
    <format id="r1" name="FFVideoFormatRateUndefined" width="1920" height="1080"/>
    <asset id="r2" name="hero" start="0s" duration="0s" hasVideo="1" format="r1">
      <media-rep kind="original-media" src="file://{quote(str(pic))}"/>
    </asset>
  </resources>
  <library><event name="Just Media"><video ref="r2" name="hero" duration="5s"/></event></library>
</fcpxml>
""",
            encoding="utf-8",
        )
        res = analyze_inputs([xml], measure_levels=False)
        self.assertEqual(res["analyzed_count"], 0)
        self.assertIn(str(memes_dir), res["suggested"]["assets"].get("media_dirs", []))
        self.assertTrue(any("no project" in n.lower() or "no timeline" in n.lower() for n in res["notes"]))

    def test_directory_input_discovers_xml_and_fcpxmld_files(self) -> None:
        exports = self.dir / "exports"
        exports.mkdir()
        (exports / "a.fcpxml").write_text(_build_event_xml(), encoding="utf-8")
        b = exports / "b.fcpxmld"
        b.mkdir()
        (b / "Info.fcpxml").write_text(_build_event_xml(), encoding="utf-8")
        res = analyze_inputs([exports], measure_levels=False)
        self.assertEqual(res["analyzed_count"], 4)

    def test_duplicate_and_empty_project_names_across_events_do_not_crash(self) -> None:
        xml = self.dir / "dups.fcpxml"
        xml.write_text(
            """<?xml version="1.0" encoding="UTF-8"?>
<!DOCTYPE fcpxml>
<fcpxml version="1.14">
  <resources>
    <format id="r1" name="FFVideoFormat1080p30" frameDuration="100/3000s" width="1920" height="1080"/>
    <asset id="r2" name="v" start="0s" duration="30s" hasVideo="1" format="r1" hasAudio="1">
      <media-rep kind="original-media" src="file:///nonexistent/v.mov"/>
    </asset>
  </resources>
  <library>
    <event name="Season 1">
      <project name="Main Cut" uid="U1">
        <sequence format="r1" duration="15s"><spine><asset-clip ref="r2" name="a" offset="0s" duration="15s"/></spine></sequence>
      </project>
    </event>
    <event name="Season 2">
      <project name="Main Cut" uid="U2">
        <sequence format="r1" duration="20s"><spine><asset-clip ref="r2" name="b" offset="0s" duration="20s"/></spine></sequence>
      </project>
      <project name="" uid="U3">
        <sequence format="r1" duration="12s"><spine><asset-clip ref="r2" name="c" offset="0s" duration="12s"/></spine></sequence>
      </project>
    </event>
  </library>
</fcpxml>
""",
            encoding="utf-8",
        )
        res = analyze_inputs([xml], measure_levels=False)
        self.assertEqual(res["analyzed_count"], 3)
        self.assertEqual([p["event"] for p in res["projects"]], ["Season 1", "Season 2", "Season 2"])


if __name__ == "__main__":
    unittest.main()

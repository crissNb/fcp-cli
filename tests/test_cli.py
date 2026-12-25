"""The command line as an agent sees it: names, errors, exit codes, and output size."""

from __future__ import annotations

from contextlib import redirect_stderr, redirect_stdout
import io
import json
import os
from pathlib import Path
import shlex
import subprocess
import tempfile
import unittest
from unittest.mock import patch

from helpers import fake_probe

from fcp_cli.cli import main
from fcp_cli.commands.ops_cmd import params_from_args
from fcp_cli.cli import build_parser, normalize_argv
from fcp_cli.core.document import FCPDocument
from fcp_cli.ops.registry import OPS, bind, cli_example
from fcp_cli.ops.timeline_ops import add_clip, overlay_clip


def run(*argv: str) -> tuple[int, str, str]:
    out, err = io.StringIO(), io.StringIO()
    with redirect_stdout(out), redirect_stderr(err), fake_probe():
        code = main(list(argv))
    return code, out.getvalue(), err.getvalue()


def real(*argv: str) -> tuple[int, str, str]:
    """Like ``run``, but files are really read."""
    out, err = io.StringIO(), io.StringIO()
    with redirect_stdout(out), redirect_stderr(err):
        code = main(list(argv))
    return code, out.getvalue(), err.getvalue()


def plain(value: object) -> object:
    """Typed values, so that the time "10" typed in a shell equals 10 in a plan."""
    if isinstance(value, dict):
        return {k: plain(v) for k, v in value.items()}
    if isinstance(value, (list, tuple)):
        return [plain(v) for v in value]
    try:
        return float(value)  # type: ignore[arg-type]
    except (TypeError, ValueError):
        return value


class CliCase(unittest.TestCase):
    def setUp(self) -> None:
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.dir = Path(tmp.name).resolve()
        old = os.getcwd()
        os.chdir(self.dir)
        self.addCleanup(os.chdir, old)
        env = patch.dict(os.environ)
        env.start()
        self.addCleanup(env.stop)
        os.environ.pop("FCP_CLI_PROFILE", None)
        user = patch("fcp_cli.profiles.USER_DIR", self.dir / "home")
        user.start()
        self.addCleanup(user.stop)
        self.xml = str(self.dir / "p.fcpxml")

    def make(self, clips: int = 1, overlays: int = 0) -> None:
        with fake_probe():
            doc = FCPDocument.create(self.xml, project_name="T", fps=60)
            for _ in range(clips):
                add_clip(doc, "/tmp/v.mov", duration="10s")
            for i in range(overlays):
                overlay_clip(doc, "/tmp/o.mov", at_time=i * 0.1, duration="0.1s", lane=1)
            doc.save(validate=False)


class Commands(CliCase):
    def test_every_documented_example_parses_to_its_plan_form(self) -> None:
        parser = build_parser()
        for op in OPS.values():
            with self.subTest(op=op.name):
                args = parser.parse_args(normalize_argv(shlex.split(cli_example(op))[1:]))
                self.assertEqual(plain(bind(op, params_from_args(op, args))[0]), plain(bind(op, op.example)[0]))

    def test_negative_coordinates_do_not_need_an_equals_sign(self) -> None:
        self.make()
        code, _, err = run("motion", "transform", self.xml, "@0", "--position", "-540,0")
        self.assertEqual((code, err), (0, ""))
        self.assertIn('position="-50 0"', Path(self.xml).read_text())

    def test_dry_run_changes_nothing(self) -> None:
        self.make()
        before = Path(self.xml).read_bytes()
        code, out, _ = run("--json", "motion", "pop-in", self.xml, "@0", "--dry-run")
        self.assertEqual(code, 0)
        self.assertTrue(json.loads(out)["dry_run"])
        self.assertEqual(Path(self.xml).read_bytes(), before)

    def test_plan_from_a_file_runs_and_reports_ids_only(self) -> None:
        self.make()
        plan = self.dir / "plan.json"
        plan.write_text(json.dumps([{"op": "title.add", "text": "hi", "at": 1, "duration": 1}]))
        code, out, _ = run("apply", self.xml, str(plan), "--json")
        self.assertEqual(code, 0)
        self.assertEqual(list(json.loads(out)["steps"][0]), ["step", "op", "id"])


class Errors(CliCase):
    def error_of(self, *argv: str) -> tuple[int, dict]:
        code, out, err = run("--json", *argv)
        self.assertEqual(out, "")
        return code, json.loads(err)["error"]

    def test_missing_project(self) -> None:
        code, err = self.error_of("project", "info", "nope.fcpxml")
        self.assertEqual((code, err["code"]), (3, "project_not_found"))

    def test_misspelled_flag_suggests_the_right_one(self) -> None:
        self.make()
        code, err = self.error_of("title", "add", self.xml, "hi", "--postion", "0,0")
        self.assertEqual((code, err["code"]), (2, "usage"))
        self.assertIn("--position", err["hint"])

    def test_unknown_command_suggests_the_right_one(self) -> None:
        code, err = self.error_of("titel", "add", self.xml, "hi")
        self.assertEqual((code, err["code"]), (2, "usage"))
        self.assertIn("title", err["hint"])

    def test_no_such_clip_lists_how_to_find_clips(self) -> None:
        self.make()
        code, err = self.error_of("motion", "pop-in", self.xml, "id:c_999")
        self.assertEqual((code, err["code"]), (3, "selector_no_match"))
        self.assertTrue(err["hint"])

    def test_unknown_sound_lists_cues(self) -> None:
        self.make()
        code, err = self.error_of("sfx", "add", self.xml, "zzqqxx", "--at", "1")
        self.assertEqual((code, err["code"]), (3, "unknown_sfx"))
        self.assertIn("whoosh", err["hint"])

    def test_missing_sound_file_is_not_treated_as_a_search(self) -> None:
        self.make()
        code, err = self.error_of("sfx", "add", self.xml, "sounds/boom.wav", "--at", "1")
        self.assertEqual((code, err["code"]), (3, "file_not_found"))

    def test_plain_text_mode_shows_message_and_hint(self) -> None:
        code, _, err = run("project", "info", "nope.fcpxml")
        self.assertEqual(code, 3)
        self.assertTrue(err.startswith("error: "))
        self.assertIn("hint: ", err)


class Hints(CliCase):
    def test_ducking_without_speech_says_how_to_name_it(self) -> None:
        self.make()
        run("audio", "music-add", self.xml, "/tmp/m.mp3")
        code, _, err = run("--json", "audio", "duck", self.xml, "lane:-10@0")
        error = json.loads(err)["error"]
        self.assertEqual((code, error["code"]), (3, "no_voice"))
        self.assertIn("dialogue", error["hint"])


class MissingFiles(CliCase):
    def test_a_missing_plan_or_storyboard_is_named(self) -> None:
        self.make()
        (self.dir / "plan-a.json").write_text("[]")
        for argv in (("apply", self.xml, "plan-b.json"), ("story", "plan", "plan-b.json")):
            with self.subTest(argv=argv):
                code, _, err = run("--json", *argv)
                error = json.loads(err)["error"]
                self.assertEqual((code, error["code"], error["message"]), (3, "file_not_found", "File not found: plan-b.json"))
                self.assertIn("plan-a.json", error["hint"])


class BoundedOutput(CliCase):
    def test_info_is_cut_off_with_a_way_to_continue(self) -> None:
        self.make(overlays=90)
        code, out, _ = run("--json", "project", "info", self.xml, "--limit", "20")
        info = json.loads(out)
        self.assertEqual(code, 0)
        self.assertEqual(len(info["clips"]), 20)
        self.assertEqual(info["truncated"]["total"], 91)
        self.assertLess(len(out), 5000)
        _, out, _ = run("--json", "project", "info", self.xml, "--limit", "20", *info["truncated"]["next"].split())
        more = json.loads(out)
        self.assertFalse({c["id"] for c in info["clips"]} & {c["id"] for c in more["clips"]})

    def test_info_can_be_narrowed_by_time_lane_and_fields(self) -> None:
        self.make(clips=3, overlays=5)
        _, out, _ = run("--json", "project", "info", self.xml, "--from", "10", "--to", "20", "--lane", "0", "--fields", "id,at")
        self.assertEqual(json.loads(out)["clips"], [{"id": "c_002", "at": 10}])

    def test_catalog_list_is_short_and_says_what_was_left_out(self) -> None:
        code, out, _ = run("--json", "catalog", "list", "--type", "video", "--limit", "5")
        res = json.loads(out)
        self.assertEqual(code, 0)
        self.assertEqual(len(res["items"]), 5)
        self.assertGreater(res["truncated"]["total"], 5)
        self.assertEqual(sorted(res["items"][0]), ["category", "name"])


class Schema(CliCase):
    def test_index_fits_in_a_small_context(self) -> None:
        code, out, _ = run("schema", "--json")
        self.assertEqual(code, 0)
        self.assertEqual(sum(len(v) for v in json.loads(out)["groups"].values()), len(OPS))
        self.assertLess(len(out), 12000)

    def test_one_operation_has_types_defaults_and_both_examples(self) -> None:
        _, out, _ = run("schema", "sfx.add", "--json")
        info = json.loads(out)["ops"][0]
        self.assertTrue(info["params"]["sfx"]["required"])
        self.assertIn("sfx add", info["cli_example"])
        self.assertEqual(info["plan_example"]["op"], "sfx.add")


class Plans(CliCase):
    def test_steps_may_be_wrapped_in_an_object(self) -> None:
        self.make()
        step = {"op": "title.add", "text": "hi", "at": 1}
        for key in ("steps", "operations"):
            path = self.dir / f"{key}.json"
            path.write_text(json.dumps({key: [step]}))
            code, _, err = run("--json", "apply", self.xml, str(path))
            self.assertEqual(code, 0, err)


class StoryAndCheck(CliCase):
    WORDS = [{"word": "hello", "start": 0.5, "end": 1.0}, {"word": "there", "start": 1.0, "end": 1.5}]

    def write(self, **story: object) -> str:
        for name in ("vo.wav", "a.png"):
            (self.dir / name).touch()
        path = self.dir / "story.json"
        path.write_text(json.dumps({"voice": "vo.wav", "words": self.WORDS, **story}))
        return str(path)

    def test_plan_checks_without_a_project_and_build_makes_it(self) -> None:
        story = self.write(beats=[{"say": "hello there", "show": "a.png"}])
        code, out, err = run("--json", "story", "plan", story)
        self.assertEqual(code, 0, err)
        self.assertEqual(json.loads(out)["beats"][0]["say"], "hello there")
        run("project", "create", self.xml)
        code, out, err = run("--json", "story", "build", self.xml, story)
        self.assertEqual(code, 0, err)
        self.assertEqual([c["name"] for c in json.loads(run("--json", "project", "info", self.xml)[1])["clips"]], ["vo", "a"])

    def test_build_adds_after_what_is_there_unless_told_to_replace(self) -> None:
        story = self.write(beats=[{"say": "hello there", "show": "a.png"}])
        run("project", "create", self.xml)
        voices = lambda: [c["name"] for c in json.loads(run("--json", "project", "info", self.xml)[1])["clips"]].count("vo")  # noqa: E731
        run("story", "build", self.xml, story)
        run("story", "build", self.xml, story)
        self.assertEqual(voices(), 2)
        code, _, err = run("story", "build", self.xml, story, "--replace")
        self.assertEqual((code, voices()), (0, 1), err)

    def test_plan_reports_missing_files_and_wrong_words_together(self) -> None:
        story = self.write(beats=[{"say": "goodbye", "show": "a.png"}, {"say": "there", "show": "zz.png"}])
        code, _, err = run("--json", "story", "plan", story)
        problems = json.loads(err)["error"]["details"]["problems"]
        self.assertEqual(code, 2)
        self.assertEqual([p["code"] for p in problems], ["words_not_found", "file_not_found"])

    def test_check_exits_4_on_mistakes_and_0_on_style_notes(self) -> None:
        self.make()
        self.assertEqual(run("--json", "project", "check", self.xml)[0], 0)
        run("title", "add", self.xml, "gone", "--at", "1", "--position", "0,-900")
        code, out, _ = run("--json", "project", "check", self.xml)
        self.assertEqual(code, 4)
        self.assertEqual(json.loads(out)["issues"][0]["code"], "off_screen")


class Preview(CliCase):
    def test_a_sheet_is_written_next_to_the_project(self) -> None:
        self.make()
        code, out, err = run("--json", "project", "preview", self.xml, "--at", "1,2.5")
        self.assertEqual(code, 0, err)
        res = json.loads(out)
        self.assertEqual([t["at"] for t in res["tiles"]], [1, 2.5])
        self.assertTrue(Path(res["file"]).is_file())
        self.assertEqual(Path(res["file"]).name, Path(self.xml).stem + ".preview.jpg")

    def test_a_range_and_count(self) -> None:
        self.make()
        out = str(self.dir / "x.png")
        res = json.loads(run("--json", "project", "preview", self.xml, "--from", "2", "--to", "4", "--count", "2", "-o", out)[1])
        self.assertEqual([t["at"] for t in res["tiles"]], [2.5, 3.5])

    def test_raw_footage_can_be_looked_through_by_its_own_time(self) -> None:
        clip = self.dir / "raw.mp4"
        subprocess.run(["ffmpeg", "-v", "error", "-f", "lavfi", "-i", "testsrc=s=320x180:d=4:r=30", "-pix_fmt", "yuv420p", str(clip)], check=True)
        out = str(self.dir / "raw.jpg")
        res = json.loads(real("--json", "media", "preview", str(clip), "--from", "1", "--to", "3", "--count", "2", "-o", out)[1])
        self.assertEqual([t["at"] for t in res["tiles"]], [1.5, 2.5])
        self.assertTrue(Path(out).is_file())
        code, _, err = real("--json", "media", "preview", str(clip), "--at", "2", "--region", "0,0,0.5,0.5", "-o", out)
        self.assertEqual(code, 0, err)

    def test_several_files_share_one_sheet(self) -> None:
        for name, size in (("a.png", "320x180"), ("b.png", "180x320")):
            subprocess.run(["ffmpeg", "-v", "error", "-f", "lavfi", "-i", f"color=red:s={size}", "-frames:v", "1", str(self.dir / name)], check=True)
        code, out, err = real("--json", "media", "preview", "a.png", "b.png", "-o", "both.jpg")
        self.assertEqual(code, 0, err)
        self.assertEqual([(t["file"], t["at"]) for t in json.loads(out)["tiles"]], [("a.png", 0), ("b.png", 0)])

    def test_times_past_the_end_are_refused(self) -> None:
        self.make()
        code, _, err = run("--json", "project", "preview", self.xml, "--at", "9999")
        self.assertEqual((code, json.loads(err)["error"]["code"]), (2, "out_of_range"))


class ProfileSelection(CliCase):
    def setUp(self) -> None:
        super().setUp()
        folder = self.dir / ".fcp-cli" / "profiles"
        folder.mkdir(parents=True)
        for name, size in (("small", 0.4), ("large", 0.9)):
            (folder / f"{name}.json").write_text(json.dumps({
                "name": name, "description": name,
                "project": {"format": "shorts", "fps": "24"},
                "defaults": {"clip.overlay": {"scale": size}},
            }))

    def overlay_scale(self, *flags: str) -> tuple[str, dict]:
        code, out, err = run("--json", "clip", "overlay", self.xml, "/tmp/o.mov", "--at", "1", "--duration", "1", *flags)
        self.assertEqual(code, 0, err)
        res = json.loads(out)
        tr = FCPDocument.load(self.xml).sequence.find(f".//asset-clip[@lane='{res['lane']}']/adjust-transform")
        return tr.attrib["scale"] if tr is not None else "", res

    def test_project_remembers_its_profile(self) -> None:
        code, out, err = run("--json", "project", "create", self.xml, "--profile", "small")
        self.assertEqual(code, 0, err)
        self.assertEqual(json.loads(out)["resolution"], "1080x1920")
        run("clip", "add", self.xml, "/tmp/v.mov", "--duration", "5")
        scale, res = self.overlay_scale()
        self.assertEqual(scale, "0.4 0.4")
        self.assertEqual(res["profile"], {"name": "small", "filled_in": {"scale": 0.4}})

    def test_flag_beats_the_project_and_none_switches_off(self) -> None:
        run("project", "create", self.xml, "--profile", "small")
        run("clip", "add", self.xml, "/tmp/v.mov", "--duration", "5")
        self.assertEqual(self.overlay_scale("--profile", "large")[0], "0.9 0.9")
        self.assertEqual(self.overlay_scale("--profile", "none")[0], "")

    def test_a_project_whose_profile_is_not_on_this_computer_says_what_to_do(self) -> None:
        run("project", "create", self.xml, "--profile", "small")
        run("clip", "add", self.xml, "/tmp/v.mov", "--duration", "5")
        (self.dir / ".fcp-cli" / "profiles" / "small.json").unlink()
        code, _, err = run("--json", "project", "info", self.xml)
        self.assertNotEqual(code, 0)
        error = json.loads(err)["error"]
        self.assertEqual(error["code"], "unknown_profile")
        self.assertIn("--profile none", error["hint"])
        self.assertIn("project file", error["message"])
        self.assertEqual(run("--json", "project", "info", self.xml, "--profile", "none")[0], 0)

    def test_use_sets_the_default_for_the_folder(self) -> None:
        self.assertEqual(run("profile", "use", "large")[0], 0)
        self.make()
        self.assertEqual(self.overlay_scale()[0], "0.9 0.9")

    def test_unknown_profile_is_refused_before_anything_changes(self) -> None:
        code, _, err = run("--json", "profile", "use", "larg")
        self.assertEqual(code, 3)
        self.assertIn("large", json.loads(err)["error"]["hint"])
        self.assertFalse((self.dir / ".fcp-cli" / "config.json").exists())

    def test_list_and_show(self) -> None:
        names = [p["name"] for p in json.loads(run("--json", "profile", "list")[1])["profiles"]]
        self.assertIn("small", names)
        shown = json.loads(run("--json", "profile", "show", "small")[1])
        self.assertEqual(shown["defaults"], {"clip.overlay": {"scale": 0.4}})


if __name__ == "__main__":
    unittest.main()

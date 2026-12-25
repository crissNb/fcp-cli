"""The operation registry: one definition drives the CLI, batch plans, schema, and profile defaults."""

from __future__ import annotations

import inspect
import unittest

from helpers import element, project

from fcp_cli import profiles
from fcp_cli.core.errors import FcpCliError
from fcp_cli.core.selectors import collect_clips
from fcp_cli.ops.batch_ops import apply_batch
from fcp_cli.ops.registry import OPS, call_op, describe_op, find_op


def profile(**defaults: dict) -> profiles.Profile:
    base = profiles.load_profile("base")
    return profiles.Profile(name="test", data={**base.data, "defaults": defaults})


class RegistryDefinition(unittest.TestCase):
    def test_every_declared_name_is_a_real_parameter(self) -> None:
        for op in OPS.values():
            real = set(inspect.signature(op.fn).parameters) - {"doc"}
            self.assertEqual({a.param for a in op.args} | set(op.hidden), real, op.name)

    def test_no_two_arguments_of_an_op_share_a_name(self) -> None:
        for op in OPS.values():
            names = [n for a in op.args for n in (a.name, *a.aliases)]
            self.assertEqual(len(names), len(set(names)), op.name)

    def test_schema_describes_every_argument(self) -> None:
        for op in OPS.values():
            info = describe_op(op.name)
            for name, arg in info["params"].items():
                self.assertTrue(arg.get("about"), f"{op.name}.{name} has no description")


class Calling(unittest.TestCase):
    def test_flag_names_and_function_names_both_work(self) -> None:
        with project() as doc:
            call_op(doc, "clip.overlay", {"media": "/tmp/a.mov", "at": 1, "in": 2, "duration": 1})
            call_op(doc, "clip.overlay", {"media_path": "/tmp/a.mov", "at_time": "4s", "in_time": "2s", "duration": "1s"})
            starts = [c.element.attrib["start"] for c in collect_clips(doc.sequence) if c.lane > 0]
            self.assertEqual(starts, ["2s", "2s"])

    def test_negative_flag_name_inverts(self) -> None:
        with project() as doc:
            res = call_op(doc, "clip.overlay", {"media": "/tmp/a.mov", "at": 1, "duration": 1, "keep_audio": True}).value
            self.assertNotEqual(element(doc, f"id:{res['id']}").attrib.get("srcEnable"), "video")

    def test_unknown_parameter_names_the_closest_one(self) -> None:
        with project() as doc, self.assertRaises(FcpCliError) as got:
            call_op(doc, "title.add", {"text": "x", "postion": [0, 0]})
        self.assertEqual(got.exception.code, "unknown_param")
        self.assertIn("position", got.exception.hint)

    def test_missing_parameter_is_reported_before_running(self) -> None:
        with project() as doc, self.assertRaises(FcpCliError) as got:
            call_op(doc, "sfx.add", {"at": 1})
        self.assertEqual(got.exception.code, "missing_param")
        self.assertIn("sfx", str(got.exception))

    def test_same_parameter_given_twice_is_an_error(self) -> None:
        with project() as doc, self.assertRaises(FcpCliError):
            call_op(doc, "title.add", {"text": "x", "at": 1, "at_time": 2})

    def test_unknown_choice_lists_the_choices(self) -> None:
        with project() as doc, self.assertRaises(FcpCliError) as got:
            call_op(doc, "clip.add", {"media": "/tmp/a.mov", "conform": "stretch"})
        self.assertIn("fill", got.exception.hint)

    def test_old_operation_names_still_work(self) -> None:
        self.assertIs(find_op("audio.fx.add"), find_op("fx.audio.add"))

    def test_unknown_operation_suggests_a_close_one(self) -> None:
        with self.assertRaises(FcpCliError) as got:
            find_op("clip.overlai")
        self.assertEqual(got.exception.code, "unknown_op")
        self.assertIn("clip.overlay", got.exception.hint)


class ProfileDefaults(unittest.TestCase):
    def test_profile_fills_what_was_not_given_and_says_so(self) -> None:
        with project() as doc, profiles.use(profile(**{"clip.overlay": {"scale": 0.7}})):
            res = call_op(doc, "clip.overlay", {"media": "/tmp/a.mov", "at": 1, "duration": 1})
            self.assertEqual(element(doc, f"id:{res.value['id']}").find("adjust-transform").attrib["scale"], "0.7 0.7")
            self.assertEqual(res.from_profile, {"scale": 0.7})

    def test_explicit_value_beats_the_profile(self) -> None:
        with project() as doc, profiles.use(profile(**{"clip.overlay": {"scale": 0.7}})):
            res = call_op(doc, "clip.overlay", {"media": "/tmp/a.mov", "at": 1, "duration": 1, "scale": 0.5})
            self.assertEqual(element(doc, f"id:{res.value['id']}").find("adjust-transform").attrib["scale"], "0.5 0.5")
            self.assertEqual(res.from_profile, {})


class Batch(unittest.TestCase):
    def test_all_mistakes_are_reported_together_and_nothing_runs(self) -> None:
        with project() as doc, self.assertRaises(FcpCliError) as got:
            apply_batch(doc, [
                {"op": "clip.add", "media": "/tmp/a.mov"},
                {"op": "clip.ad", "media": "/tmp/a.mov"},
                {"op": "title.add", "txt": "hi"},
            ])
        self.assertEqual([p["step"] for p in got.exception.details["problems"]], [1, 2])
        self.assertEqual(len(collect_clips(doc.sequence)), 1)

    def test_a_step_can_refer_to_an_earlier_step(self) -> None:
        with project() as doc:
            apply_batch(doc, [
                {"op": "clip.overlay", "media": "/tmp/a.mov", "at": 2, "duration": 1.5, "as": "hero"},
                {"op": "motion.pop_in", "target": "$hero"},
                {"op": "title.add", "text": "after", "at": "$hero.end+0.5", "duration": 1, "lane": 4},
            ])
            title = [c for c in collect_clips(doc.sequence) if c.lane == 4][0]
            self.assertAlmostEqual(title.timeline_offset.to_seconds(), 4.0, places=2)

    def test_unknown_reference_is_caught_before_running(self) -> None:
        with project() as doc, self.assertRaises(FcpCliError) as got:
            apply_batch(doc, [{"op": "motion.pop_in", "target": "$heroo"}])
        self.assertIn("$heroo", str(got.exception.details))

    def test_failure_names_the_step_and_changes_nothing(self) -> None:
        with project() as doc:
            with self.assertRaises(FcpCliError) as got:
                apply_batch(doc, [
                    {"op": "clip.add", "media": "/tmp/a.mov", "duration": "1s"},
                    {"op": "motion.pop_in", "target": "@99"},
                ])
            self.assertEqual(got.exception.details["step"], 1)
            self.assertEqual(got.exception.code, "selector_no_match")
            self.assertEqual(len(collect_clips(doc.sequence)), 1)


if __name__ == "__main__":
    unittest.main()

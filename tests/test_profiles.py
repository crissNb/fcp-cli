"""Every shipped profile must work as written: a typo in one would only show up mid-edit."""

from __future__ import annotations

import unittest

from fcp_cli import profiles
from fcp_cli.catalog.registry import get_registry
from fcp_cli.commands.profile_cmd import check_defaults
from fcp_cli.core.errors import FcpCliError
from fcp_cli.ops.audit_ops import MEASURES, audit
from fcp_cli.ops.registry import call_op, find_op
from helpers import project

SHIPPED = ("chaotic-devlog", "montage-edit", "short-form")


class Shipped(unittest.TestCase):
    def each(self):
        return [profiles.load_profile(name) for name in SHIPPED]

    def test_the_expected_profiles_ship(self) -> None:
        have = [p["name"] for p in profiles.list_profiles() if p["source"] == "shipped"]
        self.assertEqual(have, list(SHIPPED))

    def test_none_needs_a_profile_that_is_only_on_this_computer(self) -> None:
        for name in SHIPPED:
            for parent in profiles.load_profile(name).lineage:
                with self.subTest(profile=name, builds_on=parent):
                    self.assertTrue((profiles.SHIPPED_DIR / f"{parent}.json").is_file())

    def test_each_says_what_it_is_when_to_use_it_and_how_to_edit(self) -> None:
        for prof in self.each():
            with self.subTest(profile=prof.name), profiles.use(prof):
                self.assertTrue(prof.data["description"] and prof.data["when_to_use"])
                self.assertGreaterEqual(len(prof.data["brief"]), 5)

    def test_defaults_name_real_operations_and_parameters(self) -> None:
        for prof in self.each():
            with self.subTest(profile=prof.name), profiles.use(prof):
                check_defaults(prof)

    def test_every_text_and_caption_style_can_be_used(self) -> None:
        for prof in self.each():
            with self.subTest(profile=prof.name), profiles.use(prof):
                for style in prof.section("text_styles"):
                    with project() as doc:
                        call_op(doc, "title.add", {"text": "hi", "at": 0, "style": style})
                for style in prof.section("caption_styles"):
                    with project() as doc:
                        call_op(doc, "title.kinetic_captions", {"source": [{"word": "hi", "start": 0, "end": 1}], "style": style})

    def test_every_look_can_be_applied(self) -> None:
        for prof in self.each():
            with self.subTest(profile=prof.name), profiles.use(prof):
                for look in prof.section("looks"):
                    with project() as doc:
                        call_op(doc, "look.apply", {"target": "@0", "look": look, "sfx": False})

    def test_named_styles_looks_and_cues_in_defaults_exist(self) -> None:
        for prof in self.each():
            with self.subTest(profile=prof.name), profiles.use(prof):
                for op_name, values in prof.section("defaults").items():
                    for key, value in values.items():
                        if key == "sfx" or key.endswith("_sfx"):
                            self.assertTrue(value is None or isinstance(value, bool) or value in prof.section("sfx"), (op_name, key, value))
                        elif key == "look" and value:
                            self.assertIn(value, prof.section("looks"))
                        elif key == "style" and op_name != "motion.shake":
                            table = "caption_styles" if op_name == "title.kinetic_captions" else "text_styles"
                            self.assertIn(value, prof.section(table), op_name)

    def test_templates_end_in_one_that_comes_with_final_cut(self) -> None:
        for prof in self.each():
            with self.subTest(profile=prof.name), profiles.use(prof):
                for kind, table in prof.section("templates").items():
                    for alias, options in table.items():
                        last = [options][0] if isinstance(options, str) else options[-1]
                        self.assertTrue(get_registry()._resolve_direct(kind, last).source.startswith("builtin"), (alias, last))

    def test_targets_are_things_the_check_measures(self) -> None:
        for prof in self.each():
            with self.subTest(profile=prof.name), profiles.use(prof):
                self.assertLessEqual(set(prof.section("targets")), set(MEASURES))

    def test_operations_in_the_brief_exist(self) -> None:
        import re

        for prof in self.each():
            with self.subTest(profile=prof.name), profiles.use(prof):
                for line in prof.data["brief"]:
                    for op in re.findall(r"`([a-z]+(?:\.[a-z_]+)+)`", line):
                        find_op(op)

    def test_an_empty_edit_can_be_checked(self) -> None:
        for prof in self.each():
            with self.subTest(profile=prof.name), profiles.use(prof):
                with project() as doc:
                    audit(doc)


class Aliases(unittest.TestCase):
    def test_template_names_that_point_at_each_other_do_not_hang(self) -> None:
        loop = profiles.Profile("t", {"templates": {"title": {"zq-one": ["zq-two"], "zq-two": ["zq-one"]}}})
        with profiles.use(loop), self.assertRaises(FcpCliError) as got:
            get_registry().resolve("title", "zq-one")
        self.assertEqual(got.exception.code, "unknown_title")


if __name__ == "__main__":
    unittest.main()

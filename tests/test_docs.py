"""The skills and the README are run, not trusted: every command, plan, and name in them must work."""

from __future__ import annotations

from contextlib import redirect_stderr, redirect_stdout
import io
import json
from pathlib import Path
import re
import shlex
import tempfile
from typing import Any, Iterator
import unittest
from unittest.mock import patch

from helpers import project
from test_effects_behaviour import BEATS

from fcp_cli import profiles
from fcp_cli.catalog.registry import get_registry
from fcp_cli.cli import build_parser, normalize_argv
from fcp_cli.commands.profile_cmd import check_defaults
from fcp_cli.ops.batch_ops import apply_batch
from fcp_cli.ops.audit_ops import MEASURES
from fcp_cli.ops.registry import OPS, call_op
from fcp_cli.ops.story_ops import build_story

ROOT = Path(__file__).resolve().parent.parent
SKILLS = sorted(p.parent for p in (ROOT / "skills").glob("*/SKILL.md"))
GUIDE = ROOT / "how-to-add-new-profile.md"
DOCS = [ROOT / "README.md", GUIDE, *sorted((ROOT / "skills").rglob("*.md"))]
GROUPS = {name.split(".")[0] for name in OPS}


def blocks(path: Path, language: str) -> Iterator[str]:
    yield from re.findall(rf"^[ ]*```{language}\n(.*?)^[ ]*```", path.read_text(encoding="utf-8"), re.M | re.S)


def commands(path: Path) -> Iterator[str]:
    """Commands in shell blocks."""
    for block in blocks(path, "bash"):
        for line in block.replace("\\\n", " ").splitlines():
            if line.strip().startswith("fcp-cli"):
                yield line.strip()


def quoted(path: Path) -> Iterator[str]:
    """Commands mentioned in a sentence, which may leave out arguments."""
    text = re.sub(r"```.*?```", "", path.read_text(encoding="utf-8"), flags=re.S)
    yield from re.findall(r"`(fcp-cli [^`]+)`", text)


def front_matter(skill: Path) -> dict[str, str]:
    head = (skill / "SKILL.md").read_text(encoding="utf-8").split("---")[1]
    return dict(line.split(": ", 1) for line in head.strip().splitlines())


class Commands(unittest.TestCase):
    def test_every_command_is_accepted(self) -> None:
        parser = build_parser()
        for doc in DOCS:
            for line in commands(doc):
                with self.subTest(doc=str(doc.relative_to(ROOT)), command=line):
                    err = io.StringIO()
                    try:
                        with redirect_stderr(err), redirect_stdout(io.StringIO()):
                            parser.parse_args(normalize_argv(shlex.split(line, comments=True)[1:]))
                    except (SystemExit, ValueError) as exc:
                        if getattr(exc, "code", 1) != 0:
                            self.fail(err.getvalue().strip()[-300:] or str(exc))

    def test_every_command_in_a_sentence_exists(self) -> None:
        parser = build_parser()
        for doc in DOCS:
            for line in quoted(doc):
                with self.subTest(doc=str(doc.relative_to(ROOT)), command=line):
                    err = io.StringIO()
                    try:
                        with redirect_stderr(err), redirect_stdout(io.StringIO()):
                            parser.parse_args(normalize_argv(shlex.split(line)[1:]))
                    except (SystemExit, ValueError) as exc:
                        self.assertIn("arguments are required", err.getvalue() + str(exc))

    def test_every_operation_named_in_text_exists(self) -> None:
        for doc in DOCS:
            text = re.sub(r"```.*?```", "", doc.read_text(encoding="utf-8"), flags=re.S)
            for name in set(re.findall(r"`([a-z]+(?:\.[a-z_]+)+)`", text)):
                if name.split(".")[0] in GROUPS and not name.endswith((".json", ".md")):
                    with self.subTest(doc=str(doc.relative_to(ROOT)), op=name):
                        self.assertIn(name, OPS)


class Plans(unittest.TestCase):
    """Every JSON example is built for real and checked against Apple's file definition."""

    def test_every_plan_and_storyboard_builds(self) -> None:
        seen = 0
        for doc_path in DOCS:
            for n, block in enumerate(blocks(doc_path, "json")):
                with self.subTest(doc=str(doc_path.relative_to(ROOT)), block=n + 1):
                    data = json.loads(block)
                    if isinstance(data, dict) and "beats" in data:
                        self.story(data)
                    elif isinstance(data, list) or "steps" in data or "operations" in data:
                        self.plan(data if isinstance(data, list) else data.get("steps") or data["operations"])
                    else:
                        continue
                    seen += 1
        self.assertGreaterEqual(seen, 4)

    def plan(self, steps: list[dict[str, Any]]) -> None:
        first = steps[0]["op"]
        with project(clips=0 if first in ("clip.add", "montage.beat") else 6) as doc, profiles.use(profiles.load_profile("chaotic-devlog")), \
                patch("fcp_cli.ops.montage_ops.detect_beats", return_value=BEATS):
            apply_batch(doc, steps)
            result = doc.save(validate=True)
            self.assertTrue(result.valid, result.to_dict())

    def story(self, story: dict[str, Any]) -> None:
        words, t = [], 0.5
        for beat in story["beats"]:
            for w in str(beat.get("say", "")).split():
                words.append({"word": w, "start": round(t, 2), "end": round(t + 0.25, 2)})
                t += 0.25
            t += 0.5
        with project(clips=0) as doc, profiles.use(profiles.load_profile("chaotic-devlog")):
            build_story(doc, {**story, "words": words})
            result = doc.save(validate=True)
            self.assertTrue(result.valid, result.to_dict())


class ProfileGuide(unittest.TestCase):
    def test_the_example_profile_works(self) -> None:
        found = [b for b in blocks(GUIDE, "json") if "when_to_use" in b]
        self.assertEqual(len(found), 1)
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "example.json"
            path.write_text(found[0], encoding="utf-8")
            prof = profiles.load_profile(str(path))
        check_defaults(prof)
        self.assertLessEqual(set(prof.section("targets")), set(MEASURES))
        own = json.loads(found[0])
        with profiles.use(prof):
            for style in own["text_styles"]:
                with project() as doc:
                    call_op(doc, "title.add", {"text": "hi", "at": 0, "style": style})
            for values in own["defaults"].values():
                if "sfx" in values:
                    self.assertIn(values["sfx"], prof.section("sfx"))

    def test_it_explains_every_section(self) -> None:
        text = GUIDE.read_text(encoding="utf-8")
        for section in profiles.SECTIONS:
            with self.subTest(section=section):
                self.assertIn(f"`{section}`", text)

    def test_it_explains_every_measure(self) -> None:
        text = GUIDE.read_text(encoding="utf-8")
        for measure in MEASURES:
            with self.subTest(measure=measure):
                self.assertIn(f"`{measure}`", text)


class Names(unittest.TestCase):
    def test_every_listed_effect_and_transition_is_installed(self) -> None:
        reg = get_registry()
        page = next(p for p in DOCS if p.name == "effects-and-audio.md").read_text(encoding="utf-8")
        for title, kind in (("Video effects", "video"), ("Transitions", "transition"), ("Audio effects", "audio"), ("Sounds", "sfx")):
            section = re.search(rf"^## {title}\n(.*?)(?=^## |\Z)", page, re.M | re.S)
            self.assertIsNotNone(section, f"no section called {title}")
            for line in re.findall(r"^- .*$", section.group(1), re.M):  # type: ignore[union-attr]
                for name in re.findall(r"`([a-z0-9-]+)`", line):
                    with self.subTest(kind=kind, name=name):
                        self.assertTrue(self.known(reg, kind, name))

    @staticmethod
    def known(reg: Any, kind: str, name: str) -> bool:
        try:
            if kind == "sfx":
                return bool(reg.search_sfx(name))
            return reg.resolve(kind, name) is not None
        except (ValueError, KeyError):
            return False


class SkillRules(unittest.TestCase):
    """https://platform.claude.com/docs/en/agents-and-tools/agent-skills/best-practices"""

    def test_names_and_descriptions(self) -> None:
        self.assertTrue(SKILLS)
        for skill in SKILLS:
            with self.subTest(skill=skill.name):
                meta = front_matter(skill)
                self.assertEqual(meta["name"], skill.name)
                self.assertRegex(meta["name"], r"^[a-z0-9]+(-[a-z0-9]+)*$")
                self.assertLessEqual(len(meta["name"]), 64)
                self.assertNotRegex(meta["name"], "claude|anthropic")
                self.assertLessEqual(len(meta["description"]), 1024)
                self.assertIn("Use when", meta["description"])
                self.assertNotRegex(meta["description"], r"\b(I|you|your)\b|[<>]")

    def test_length_links_and_contents(self) -> None:
        for skill in SKILLS:
            body = (skill / "SKILL.md").read_text(encoding="utf-8")
            self.assertLess(len(body.splitlines()), 500)
            linked = set(re.findall(r"\]\((references/[^)#]+)", body))
            present = {str(p.relative_to(skill)) for p in (skill / "references").glob("*.md")}
            self.assertEqual(linked, present, f"{skill.name}: every reference is linked from SKILL.md, and every link works")
            for ref in sorted(present):
                with self.subTest(skill=skill.name, ref=ref):
                    text = (skill / ref).read_text(encoding="utf-8")
                    self.assertNotRegex(text, r"\]\((?!http)[^)#]+\.md", "references are one level deep")
                    if len(text.splitlines()) > 100:
                        self.assertIn("## Contents", text)

    def test_links_in_the_root_files_work(self) -> None:
        for doc in (ROOT / "README.md", GUIDE):
            for link in re.findall(r"\]\((?!http|#)([^)#]+)", doc.read_text(encoding="utf-8")):
                with self.subTest(doc=doc.name, link=link):
                    self.assertTrue((ROOT / link).exists())

    def test_the_readme_leads_to_the_profile_guide(self) -> None:
        self.assertIn(f"]({GUIDE.name})", (ROOT / "README.md").read_text(encoding="utf-8"))

    def test_site_copy_buttons_match_their_code_blocks(self) -> None:
        import html

        page = (ROOT / "docs" / "index.html").read_text(encoding="utf-8")
        # Hero install box
        box = re.search(
            r'<div class="install-box">\s*<pre><code>(.*?)</code></pre>\s*<button[^>]*data-copy="([^"]*)"',
            page,
            flags=re.S,
        )
        self.assertIsNotNone(box)
        raw_code = re.sub(r"<span[^>]*>\$</span>\s*", "", box.group(1))  # type: ignore[union-attr]
        code_lines = [line.strip() for line in html.unescape(raw_code).strip().splitlines() if line.strip()]
        copy_lines = [line.strip() for line in html.unescape(box.group(2)).strip().splitlines() if line.strip()]  # type: ignore[union-attr]
        self.assertEqual(copy_lines, code_lines)

        # Console prompt & utility strip copy buttons
        prompts = re.findall(
            r'<div class="(?:console-prompt|utility-pill)">[^<]*(?:<span[^>]*>[^<]*</span>\s*)?<code>(.*?)</code>\s*<button[^>]*data-copy="([^"]*)"',
            page,
            flags=re.S,
        )
        self.assertGreaterEqual(len(prompts), 3)
        for text_html, copy_attr in prompts:
            self.assertEqual(html.unescape(copy_attr).strip(), html.unescape(text_html).strip())

    def test_three_evaluations_per_skill(self) -> None:
        for skill in SKILLS:
            with self.subTest(skill=skill.name):
                cases = [json.loads(p.read_text(encoding="utf-8")) for p in sorted((skill / "evaluations").glob("*.json"))]
                self.assertGreaterEqual(len(cases), 3)
                for case in cases:
                    self.assertEqual(set(case), {"skills", "query", "files", "expected_behavior"})
                    self.assertIn(skill.name, case["skills"])
                    self.assertGreaterEqual(len(case["expected_behavior"]), 3)


if __name__ == "__main__":
    unittest.main()

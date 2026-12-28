"""Tests for discovering and wheel-bundling repo-root Agent Skills."""

from __future__ import annotations

from pathlib import Path
import shutil
import subprocess
import sys
import tempfile
import unittest
import zipfile

from fcp_cli.core.errors import FcpCliError
from fcp_cli.skills_bundle import (
    bundled_antigravity_manifest,
    bundled_skills_dir,
    discover_skills,
)

ROOT = Path(__file__).resolve().parent.parent


class SkillsBundleTests(unittest.TestCase):
    def test_discovers_repo_skills_and_manifest_in_source_checkout(self) -> None:
        root = bundled_skills_dir()
        names = [p.name for p in discover_skills(root)]
        self.assertIn("creating-editing-profiles", names)
        self.assertIn("editing-final-cut-pro", names)
        self.assertIn("editing-viral-youtube", names)
        manifest = bundled_antigravity_manifest()
        self.assertEqual(manifest["name"], "fcp-cli")

    def test_falls_back_to_wheel_bundled_directory_when_repo_skills_absent(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            fake_repo = Path(tmp) / "empty"
            fake_pkg = Path(tmp) / "site-packages" / "fcp_cli"
            (fake_pkg / "_bundled" / "skills" / "demo-skill").mkdir(parents=True)
            (fake_pkg / "_bundled" / "skills" / "demo-skill" / "SKILL.md").write_text(
                "---\nname: demo-skill\n---\n", encoding="utf-8"
            )
            (fake_pkg / "_bundled" / "antigravity-plugin.json").write_text(
                '{"name": "fcp-cli"}', encoding="utf-8"
            )
            found = bundled_skills_dir(repo_root=fake_repo, package_dir=fake_pkg)
            self.assertEqual(found, fake_pkg / "_bundled" / "skills")
            self.assertEqual([p.name for p in discover_skills(found)], ["demo-skill"])
            self.assertEqual(
                bundled_antigravity_manifest(repo_root=fake_repo, package_dir=fake_pkg)["name"],
                "fcp-cli",
            )

    def test_raises_structured_error_when_no_skills_found(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            with self.assertRaises(FcpCliError) as ctx:
                bundled_skills_dir(repo_root=Path(tmp), package_dir=Path(tmp))
            self.assertEqual(ctx.exception.code, "skills_not_found")

    def test_wheel_build_includes_skills_without_dotfiles(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            if shutil.which("uv"):
                out_dir = Path(tmp) / "dist"
                proc = subprocess.run(
                    ["uv", "build", "--wheel", "--out-dir", str(out_dir)],
                    cwd=ROOT,
                    capture_output=True,
                    text=True,
                    check=False,
                )
                shutil.rmtree(ROOT / "build", ignore_errors=True)
                self.assertEqual(proc.returncode, 0, proc.stderr or proc.stdout)
                wheels = list(out_dir.glob("*.whl"))
                self.assertEqual(len(wheels), 1)
                with zipfile.ZipFile(wheels[0]) as zf:
                    names = [n for n in zf.namelist() if n.startswith("fcp_cli/_bundled/")]
                self.assertIn("fcp_cli/_bundled/skills/creating-editing-profiles/SKILL.md", names)
                self.assertIn("fcp_cli/_bundled/skills/editing-final-cut-pro/SKILL.md", names)
                self.assertIn("fcp_cli/_bundled/skills/editing-viral-youtube/SKILL.md", names)
                self.assertIn("fcp_cli/_bundled/antigravity-plugin.json", names)
                dotfiles = [n for n in names if Path(n).name.startswith(".")]
                self.assertEqual(dotfiles, [], f"Unexpected dotfiles in wheel bundle: {dotfiles}")
                return

            build_lib = Path(tmp) / "lib"
            proc = subprocess.run(
                [sys.executable, str(ROOT / "setup.py"), "build_py", "--build-lib", str(build_lib)],
                cwd=ROOT,
                capture_output=True,
                text=True,
                check=False,
            )
            self.assertEqual(proc.returncode, 0, proc.stderr or proc.stdout)
            bundled = build_lib / "fcp_cli" / "_bundled"
            self.assertTrue((bundled / "skills" / "editing-final-cut-pro" / "SKILL.md").is_file())
            self.assertTrue((bundled / "skills" / "editing-viral-youtube" / "SKILL.md").is_file())
            self.assertTrue((bundled / "antigravity-plugin.json").is_file())
            dotfiles = [p for p in bundled.rglob("*") if p.name.startswith(".")]
            self.assertEqual(dotfiles, [], f"Unexpected dotfiles in wheel bundle: {dotfiles}")


if __name__ == "__main__":
    unittest.main()

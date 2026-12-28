"""Packaging hook: bundle repo-root skills and plugin manifest into built wheels."""

from __future__ import annotations

from pathlib import Path
import shutil

from setuptools import setup
from setuptools.command.build_py import build_py

ROOT = Path(__file__).resolve().parent


def _ignore_junk(_directory: str, names: list[str]) -> set[str]:
    return {n for n in names if n.startswith(".") or n == "__pycache__"}


class BuildPyWithSkills(build_py):
    def run(self) -> None:
        super().run()
        self._bundled_outputs: list[str] = []
        dest_root = Path(self.build_lib) / "fcp_cli" / "_bundled"
        skills_src = ROOT / "skills"
        if skills_src.is_dir():
            skills_dest = dest_root / "skills"
            if skills_dest.exists():
                shutil.rmtree(skills_dest)
            shutil.copytree(skills_src, skills_dest, ignore=_ignore_junk)
            self._bundled_outputs.extend(str(p) for p in sorted(skills_dest.rglob("*")) if p.is_file())

        manifest_src = ROOT / ".antigravity-plugin" / "plugin.json"
        if manifest_src.is_file():
            dest_root.mkdir(parents=True, exist_ok=True)
            manifest_dest = dest_root / "antigravity-plugin.json"
            shutil.copy2(manifest_src, manifest_dest)
            self._bundled_outputs.append(str(manifest_dest))

    def get_outputs(self, include_bytecode: bool = True) -> list[str]:
        outputs = list(super().get_outputs(include_bytecode=include_bytecode))
        for path in getattr(self, "_bundled_outputs", ()):
            if path not in outputs:
                outputs.append(path)
        return outputs


setup(cmdclass={"build_py": BuildPyWithSkills})

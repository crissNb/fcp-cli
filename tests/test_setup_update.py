"""Tests for interactive fcp-cli setup, skill syncing, and fcp-cli update."""

from __future__ import annotations

from contextlib import redirect_stderr, redirect_stdout
import io
import json
import os
from pathlib import Path
import subprocess
import tempfile
import unittest
from unittest.mock import patch

from fcp_cli.cli import main
from fcp_cli.core.errors import EXIT_TOOL, FcpCliError, ToolError
from fcp_cli.ops.setup_ops import (
    HARNESSES,
    check_environment,
    detect_harnesses,
    download_whisper_model,
    install_brew_packages,
    install_skills,
    update_cli,
)


def _run_cli(*argv: str) -> tuple[int, str, str]:
    out, err = io.StringIO(), io.StringIO()
    with redirect_stdout(out), redirect_stderr(err):
        code = main(list(argv))
    return code, out.getvalue(), err.getvalue()


def _make_fake_skills(root: Path, names: tuple[str, ...] = ("editing-final-cut-pro", "editing-viral-youtube")) -> Path:
    for name in names:
        d = root / name
        d.mkdir(parents=True, exist_ok=True)
        (d / "SKILL.md").write_text(f"---\nname: {name}\ndescription: Use when testing {name}.\n---\n# {name}\n", encoding="utf-8")
    return root


class SetupAndUpdateTests(unittest.TestCase):
    def setUp(self) -> None:
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name).resolve()
        self.home = self.root / "home"
        self.home.mkdir()
        self.skills_src = _make_fake_skills(self.root / "src-skills")

    def test_detect_harnesses_finds_dirs_and_binaries(self) -> None:
        (self.home / ".claude").mkdir()
        (self.home / ".gemini" / "config").mkdir(parents=True)

        def fake_which(name: str) -> str | None:
            return "/usr/local/bin/codex" if name == "codex" else None

        with patch("fcp_cli.ops.setup_ops.shutil.which", side_effect=fake_which):
            found = detect_harnesses(home=self.home)
        self.assertEqual(found, ["claude", "codex", "antigravity"])

    def test_global_install_creates_canonical_copies_symlinks_and_antigravity_plugin(self) -> None:
        cfg_dir = self.home / ".config" / "fcp-cli"
        cfg_dir.mkdir(parents=True)
        (cfg_dir / "config.json").write_text(json.dumps({"profile": "my-style"}) + "\n", encoding="utf-8")

        res = install_skills(
            agents=list(HARNESSES),
            home=self.home,
            skills_root=self.skills_src,
        )
        self.assertEqual(sorted(res["skills"]), ["editing-final-cut-pro", "editing-viral-youtube"])
        self.assertEqual(res["agents"], list(HARNESSES))

        for skill in ("editing-final-cut-pro", "editing-viral-youtube"):
            canonical = self.home / ".agents" / "skills" / skill
            self.assertTrue((canonical / "SKILL.md").is_file())
            for harness_dir in (
                self.home / ".claude" / "skills" / skill,
                self.home / ".codex" / "skills" / skill,
                self.home / ".config" / "opencode" / "skills" / skill,
                self.home / ".cursor" / "skills" / skill,
            ):
                self.assertTrue(harness_dir.is_symlink(), str(harness_dir))
                self.assertEqual(harness_dir.resolve(), canonical.resolve())

            agy_skill = self.home / ".gemini" / "config" / "plugins" / "fcp-cli" / "skills" / skill / "SKILL.md"
            self.assertTrue(agy_skill.is_file())
            self.assertFalse(agy_skill.parent.is_symlink())

        plugin_json = self.home / ".gemini" / "config" / "plugins" / "fcp-cli" / "plugin.json"
        self.assertTrue(plugin_json.is_file())
        self.assertEqual(json.loads(plugin_json.read_text(encoding="utf-8"))["name"], "fcp-cli")
        # Never create or touch Antigravity's config.json
        self.assertFalse((self.home / ".gemini" / "config" / "config.json").exists())

        # Preserves sibling keys like "profile"
        saved = json.loads((cfg_dir / "config.json").read_text(encoding="utf-8"))
        self.assertEqual(saved["profile"], "my-style")
        self.assertEqual(saved["setup"]["agents"], list(HARNESSES))
        self.assertEqual(sorted(saved["setup"]["skills"]), ["editing-final-cut-pro", "editing-viral-youtube"])

    def test_preserves_unrelated_user_skills_replaces_broken_symlink_and_refuses_unmanaged_dir(self) -> None:
        # Unrelated user skill in ~/.claude/skills and ~/.agents/skills
        custom_claude = self.home / ".claude" / "skills" / "custom-user-skill"
        custom_claude.mkdir(parents=True)
        (custom_claude / "SKILL.md").write_text("mine\n", encoding="utf-8")

        custom_agents = self.home / ".agents" / "skills" / "other-tool"
        custom_agents.mkdir(parents=True)
        (custom_agents / "SKILL.md").write_text("other\n", encoding="utf-8")

        # Broken symlink at a managed target
        broken = self.home / ".claude" / "skills" / "editing-final-cut-pro"
        broken.symlink_to(self.root / "nonexistent-old-target")
        self.assertTrue(broken.is_symlink())
        self.assertFalse(broken.exists())

        # Real unmanaged directory at a harness target (not previously recorded in setup)
        unmanaged = self.home / ".cursor" / "skills" / "editing-viral-youtube"
        unmanaged.mkdir(parents=True)
        (unmanaged / "SKILL.md").write_text("handcrafted local override\n", encoding="utf-8")

        res = install_skills(
            agents=["claude", "cursor"],
            home=self.home,
            skills_root=self.skills_src,
        )
        # Unrelated skills untouched
        self.assertEqual((custom_claude / "SKILL.md").read_text(encoding="utf-8"), "mine\n")
        self.assertEqual((custom_agents / "SKILL.md").read_text(encoding="utf-8"), "other\n")
        # Broken symlink replaced cleanly
        self.assertTrue(broken.is_symlink())
        self.assertEqual(broken.resolve(), (self.home / ".agents" / "skills" / "editing-final-cut-pro").resolve())
        # Unmanaged real directory was NOT clobbered and is reported in skipped
        self.assertFalse(unmanaged.is_symlink())
        self.assertEqual((unmanaged / "SKILL.md").read_text(encoding="utf-8"), "handcrafted local override\n")
        self.assertTrue(any("editing-viral-youtube" in str(item) for item in res.get("skipped", [])))

    def test_declarative_agent_deselect_and_agents_none_clean_up(self) -> None:
        # Unrelated skill in ~/.agents/skills must survive --agents none
        keep = self.home / ".agents" / "skills" / "keep-me"
        keep.mkdir(parents=True)
        (keep / "SKILL.md").write_text("keep\n", encoding="utf-8")

        install_skills(agents=["claude", "antigravity"], home=self.home, skills_root=self.skills_src)
        self.assertTrue((self.home / ".gemini" / "config" / "plugins" / "fcp-cli").is_dir())
        self.assertTrue((self.home / ".claude" / "skills" / "editing-final-cut-pro").is_symlink())

        # Deselect antigravity
        install_skills(agents=["claude"], home=self.home, skills_root=self.skills_src)
        self.assertFalse((self.home / ".gemini" / "config" / "plugins" / "fcp-cli").exists())
        self.assertTrue((self.home / ".claude" / "skills" / "editing-final-cut-pro").is_symlink())

        # Deselect all via none
        res = install_skills(agents=[], home=self.home, skills_root=self.skills_src)
        self.assertEqual(res["agents"], [])
        self.assertEqual(res["skills"], [])
        self.assertFalse((self.home / ".claude" / "skills" / "editing-final-cut-pro").exists())
        self.assertFalse((self.home / ".agents" / "skills" / "editing-final-cut-pro").exists())
        self.assertTrue((keep / "SKILL.md").is_file())

    def test_project_scope_uses_dot_agents_and_relative_symlinks_only_for_claude_cursor(self) -> None:
        proj = self.root / "my-video"
        proj.mkdir()
        res = install_skills(
            agents=list(HARNESSES),
            project_dir=proj,
            home=self.home,
            skills_root=self.skills_src,
        )
        self.assertEqual(res["scope"], "project")
        for skill in ("editing-final-cut-pro", "editing-viral-youtube"):
            self.assertTrue((proj / ".agents" / "skills" / skill / "SKILL.md").is_file())
            for rel_target in (proj / ".claude" / "skills" / skill, proj / ".cursor" / "skills" / skill):
                self.assertTrue(rel_target.is_symlink())
                self.assertEqual(os.readlink(rel_target), f"../../.agents/skills/{skill}")

        # No extra dotfolders for codex/opencode/antigravity in project scope
        self.assertFalse((proj / ".codex").exists())
        self.assertFalse((proj / ".opencode").exists())
        self.assertFalse((proj / ".gemini").exists())
        # State recorded in project .fcp-cli/config.json, not home
        self.assertTrue((proj / ".fcp-cli" / "config.json").is_file())
        self.assertFalse((self.home / ".config" / "fcp-cli" / "config.json").exists())

    def test_obsolete_skill_pruned_on_resync(self) -> None:
        old_src = _make_fake_skills(self.root / "old-skills", ("old-removed-skill", "editing-final-cut-pro"))
        install_skills(agents=["claude", "antigravity"], home=self.home, skills_root=old_src)
        self.assertTrue((self.home / ".agents" / "skills" / "old-removed-skill").is_dir())
        self.assertTrue((self.home / ".claude" / "skills" / "old-removed-skill").is_symlink())
        self.assertTrue((self.home / ".gemini" / "config" / "plugins" / "fcp-cli" / "skills" / "old-removed-skill").is_dir())

        new_src = _make_fake_skills(self.root / "new-skills", ("editing-final-cut-pro", "editing-viral-youtube"))
        res = install_skills(agents=None, home=self.home, skills_root=new_src)
        self.assertIn("old-removed-skill", res["removed_skills"])
        self.assertFalse((self.home / ".agents" / "skills" / "old-removed-skill").exists())
        self.assertFalse((self.home / ".claude" / "skills" / "old-removed-skill").exists())
        self.assertFalse((self.home / ".gemini" / "config" / "plugins" / "fcp-cli" / "skills" / "old-removed-skill").exists())
        self.assertTrue((self.home / ".claude" / "skills" / "editing-viral-youtube").is_symlink())

    def test_whisper_model_download_atomic_and_cleans_up_part_on_failure(self) -> None:
        dest = self.home / ".cache" / "whisper.cpp"

        class _FakeResponse:
            def __init__(self, chunks: list[bytes], fail: bool = False) -> None:
                self._chunks = iter(chunks)
                self._fail = fail
                self.headers = {"Content-Length": str(sum(len(c) for c in chunks))}

            def read(self, _n: int = -1) -> bytes:
                try:
                    return next(self._chunks)
                except StopIteration:
                    if self._fail:
                        raise OSError("connection reset")
                    return b""

            def __enter__(self):
                return self

            def __exit__(self, *_a):
                return False

        # Failure leaves no .bin and no .part
        with patch("fcp_cli.ops.setup_ops.urllib.request.urlopen", return_value=_FakeResponse([b"partial"], fail=True)):
            with self.assertRaises(ToolError) as ctx:
                download_whisper_model("turbo", dest_dir=dest)
            self.assertEqual(ctx.exception.code, "download_failed")
        self.assertFalse(any(dest.glob("*.bin")) if dest.exists() else False)
        self.assertFalse(any(dest.glob("*.part")) if dest.exists() else False)

        # Success atomically moves .part -> .bin
        with patch("fcp_cli.ops.setup_ops.urllib.request.urlopen", return_value=_FakeResponse([b"abc", b"def"])):
            res = download_whisper_model("turbo", dest_dir=dest)
        model_file = Path(res["path"])
        self.assertTrue(model_file.is_file())
        self.assertEqual(model_file.read_bytes(), b"abcdef")
        self.assertEqual(list(dest.glob("*.part")), [])

    def test_missing_brew_raises_structured_tool_error(self) -> None:
        with patch("fcp_cli.ops.setup_ops.shutil.which", return_value=None):
            with self.assertRaises(ToolError) as ctx:
                install_brew_packages(["ffmpeg"])
            self.assertEqual(ctx.exception.code, "missing_brew")
            self.assertIn("brew", ctx.exception.hint or "")

    def test_setup_check_cli_exit_codes_and_json(self) -> None:
        with patch("fcp_cli.ops.setup_ops.Path.home", return_value=self.home), \
             patch("fcp_cli.ops.setup_ops.shutil.which", return_value=None), \
             patch("fcp_cli.ops.setup_ops.find_model", side_effect=FcpCliError("none", code="missing_model")):
            code, out, _ = _run_cli("setup", "--check", "--json")
            self.assertEqual(code, EXIT_TOOL)
            data = json.loads(out)
            self.assertFalse(data["ready"])
            self.assertIn("ffmpeg", data["missing"])

        # Now satisfy all requirements
        install_skills(agents=["claude"], home=self.home, skills_root=self.skills_src)
        with patch("fcp_cli.ops.setup_ops.Path.home", return_value=self.home), \
             patch("fcp_cli.ops.setup_ops.shutil.which", side_effect=lambda n: f"/opt/homebrew/bin/{n}"), \
             patch("fcp_cli.ops.setup_ops.find_model", return_value=self.home / "ggml-large-v3-turbo-q5_0.bin"), \
             patch("fcp_cli.ops.setup_ops.bundled_skills_dir", return_value=self.skills_src):
            code, out, _ = _run_cli("setup", "--check", "--json")
            self.assertEqual(code, 0)
            self.assertTrue(json.loads(out)["ready"])

    def test_update_skips_skills_for_marketplace_user_and_refreshes_configured_global_and_project(self) -> None:
        calls: list[list[str]] = []

        def fake_run(cmd: list[str], **_kw):
            calls.append(list(cmd))
            if "setup" in cmd:
                if "--if-configured" in cmd and "--project" not in cmd and not (self.home / ".config" / "fcp-cli" / "config.json").is_file():
                    return subprocess.CompletedProcess(cmd, 0, stdout=json.dumps({"skipped": True, "reason": "not_configured"}), stderr="")
                return subprocess.CompletedProcess(cmd, 0, stdout=json.dumps({"skills": ["editing-final-cut-pro"], "agents": ["claude"]}), stderr="")
            return subprocess.CompletedProcess(cmd, 0, stdout="Upgraded fcp-cli\n", stderr="")

        # 1. Marketplace/CLI-only user (no config.json["setup"])
        with patch("fcp_cli.ops.setup_ops.detect_install_mode", return_value={"mode": "uv_tool", "url": "git+https://github.com/crissNb/fcp-cli.git"}), \
             patch("fcp_cli.ops.setup_ops.shutil.which", side_effect=lambda n: f"/usr/local/bin/{n}" if n in ("uv", "fcp-cli") else None), \
             patch("fcp_cli.ops.setup_ops.subprocess.run", side_effect=fake_run):
            res = update_cli(home=self.home, cwd=self.root)
        self.assertTrue(
            any(Path(c[0]).name == "uv" and c[1:] == ["tool", "upgrade", "fcp-cli", "--reinstall"] for c in calls),
            calls,
        )
        self.assertTrue(res["skills"]["global"]["skipped"])
        self.assertIn("fcp-cli setup", res["skills"]["global"].get("hint", ""))
        self.assertFalse((self.home / ".claude" / "skills").exists())

        # 2. Configured global + configured project folder
        calls.clear()
        install_skills(agents=["claude"], home=self.home, skills_root=self.skills_src)
        proj = self.root / "proj"
        proj.mkdir()
        install_skills(agents=["claude"], project_dir=proj, home=self.home, skills_root=self.skills_src)

        with patch("fcp_cli.ops.setup_ops.detect_install_mode", return_value={"mode": "uv_tool", "url": "git+https://github.com/crissNb/fcp-cli.git"}), \
             patch("fcp_cli.ops.setup_ops.shutil.which", side_effect=lambda n: f"/usr/local/bin/{n}" if n in ("uv", "fcp-cli") else None), \
             patch("fcp_cli.ops.setup_ops.subprocess.run", side_effect=fake_run):
            res = update_cli(home=self.home, cwd=proj)
        # Fresh subprocess calls for global AND project
        setup_cmds = [c for c in calls if "setup" in c]
        self.assertEqual(len(setup_cmds), 2)
        self.assertIn("--if-configured", setup_cmds[0])
        self.assertNotIn("--project", setup_cmds[0])
        self.assertIn("--project", setup_cmds[1])
        self.assertIn("--if-configured", setup_cmds[1])
        self.assertFalse(res["skills"]["global"].get("skipped", False))
        self.assertIn("project", res["skills"])

    def test_update_editable_clean_pull_and_dirty_repo_refusal(self) -> None:
        repo = self.root / "repo"
        repo.mkdir()
        (repo / ".git").mkdir()

        # Dirty repo refused
        def dirty_run(cmd: list[str], **_kw):
            if "status" in cmd:
                return subprocess.CompletedProcess(cmd, 0, stdout=" M README.md\n", stderr="")
            raise AssertionError(f"Unexpected command: {cmd}")

        with patch("fcp_cli.ops.setup_ops.detect_install_mode", return_value={"mode": "editable_git", "repo_dir": str(repo)}), \
             patch("fcp_cli.ops.setup_ops.subprocess.run", side_effect=dirty_run):
            with self.assertRaises(FcpCliError) as ctx:
                update_cli(home=self.home, cwd=repo)
            self.assertEqual(ctx.exception.code, "dirty_repo")
            self.assertIn("--skills-only", ctx.exception.hint or "")

        # Clean repo runs git pull --ff-only
        seen: list[list[str]] = []

        def clean_run(cmd: list[str], **_kw):
            seen.append(list(cmd))
            if "status" in cmd:
                return subprocess.CompletedProcess(cmd, 0, stdout="", stderr="")
            if "pull" in cmd:
                return subprocess.CompletedProcess(cmd, 0, stdout="Already up to date.\n", stderr="")
            return subprocess.CompletedProcess(cmd, 0, stdout=json.dumps({"skipped": True}), stderr="")

        with patch("fcp_cli.ops.setup_ops.detect_install_mode", return_value={"mode": "editable_git", "repo_dir": str(repo)}), \
             patch("fcp_cli.ops.setup_ops.shutil.which", return_value="/usr/local/bin/fcp-cli"), \
             patch("fcp_cli.ops.setup_ops.subprocess.run", side_effect=clean_run):
            res = update_cli(home=self.home, cwd=repo)
        self.assertEqual(res["mode"], "editable_git")
        self.assertTrue(any("pull" in c and "--ff-only" in c for c in seen))

    def test_update_check_mode_is_read_only(self) -> None:
        def fake_run(cmd: list[str], **_kw):
            if "ls-remote" in cmd:
                return subprocess.CompletedProcess(cmd, 0, stdout="deadbeef1234567890\tHEAD\n", stderr="")
            raise AssertionError(f"Unexpected command: {cmd}")

        with patch("fcp_cli.ops.setup_ops.detect_install_mode", return_value={"mode": "uv_tool", "commit": "aaaa111122223333", "url": "https://github.com/crissNb/fcp-cli.git"}), \
             patch("fcp_cli.ops.setup_ops.subprocess.run", side_effect=fake_run), \
             patch("fcp_cli.ops.setup_ops.Path.home", return_value=self.home):
            code, out, _ = _run_cli("update", "--check", "--json")
        self.assertEqual(code, 0)
        data = json.loads(out)
        self.assertFalse(data["up_to_date"])
        self.assertEqual(data["remote_commit"], "deadbeef1234567890")
        self.assertEqual(data["local_commit"], "aaaa111122223333")

    def test_update_missing_uv_raises_missing_uv_not_unsupported_install(self) -> None:
        fake_direct = json.dumps({"url": "https://github.com/crissNb/fcp-cli.git", "vcs_info": {"vcs": "git", "commit_id": "abc"}})

        class _FakeDist:
            def read_text(self, name: str) -> str | None:
                return fake_direct if name == "direct_url.json" else None

        with patch("fcp_cli.ops.setup_ops.importlib.metadata.distribution", return_value=_FakeDist()), \
             patch("fcp_cli.ops.setup_ops.shutil.which", return_value=None), \
             patch("fcp_cli.ops.setup_ops.sys.prefix", "/Users/me/.local/share/uv/tools/fcp-cli"), \
             patch("fcp_cli.ops.setup_ops.Path.exists", return_value=False):
            with self.assertRaises(ToolError) as ctx:
                update_cli(home=self.home, cwd=self.root)
            self.assertEqual(ctx.exception.code, "missing_uv")

    def test_whisper_model_download_rejects_truncated_body_and_cleans_up_on_keyboard_interrupt(self) -> None:
        dest = self.home / ".cache" / "whisper.cpp"

        class _TruncatedResponse:
            headers = {"Content-Length": "100"}

            def __init__(self) -> None:
                self._chunks = iter([b"short"])

            def read(self, _n: int = -1) -> bytes:
                return next(self._chunks, b"")

            def __enter__(self):
                return self

            def __exit__(self, *_a):
                return False

        with patch("fcp_cli.ops.setup_ops.urllib.request.urlopen", return_value=_TruncatedResponse()):
            with self.assertRaises(ToolError) as ctx:
                download_whisper_model("turbo", dest_dir=dest)
            self.assertEqual(ctx.exception.code, "download_failed")
        self.assertEqual(list(dest.glob("*.bin")), [])
        self.assertEqual(list(dest.glob("*.part")), [])

        class _InterruptResponse:
            headers = {"Content-Length": "100"}

            def read(self, _n: int = -1) -> bytes:
                raise KeyboardInterrupt()

            def __enter__(self):
                return self

            def __exit__(self, *_a):
                return False

        with patch("fcp_cli.ops.setup_ops.urllib.request.urlopen", return_value=_InterruptResponse()):
            with self.assertRaises(KeyboardInterrupt):
                download_whisper_model("turbo", dest_dir=dest)
        self.assertEqual(list(dest.glob("*.bin")), [])
        self.assertEqual(list(dest.glob("*.part")), [])

    def test_agents_none_without_prior_setup_preserves_unmanaged_canonical_skills(self) -> None:
        existing = self.home / ".agents" / "skills" / "editing-final-cut-pro"
        existing.mkdir(parents=True)
        (existing / "SKILL.md").write_text("installed via npx skills\n", encoding="utf-8")

        install_skills(agents=[], home=self.home, skills_root=self.skills_src)
        self.assertTrue((existing / "SKILL.md").is_file())
        self.assertEqual((existing / "SKILL.md").read_text(encoding="utf-8"), "installed via npx skills\n")

    def test_setup_text_output_names_skipped_unmanaged_directory(self) -> None:
        unmanaged = self.home / ".cursor" / "skills" / "editing-viral-youtube"
        unmanaged.mkdir(parents=True)
        (unmanaged / "SKILL.md").write_text("mine\n", encoding="utf-8")

        with patch("fcp_cli.ops.setup_ops.Path.home", return_value=self.home), \
             patch("fcp_cli.ops.setup_ops.bundled_skills_dir", return_value=self.skills_src):
            code, out, err = _run_cli("setup", "--skills-only", "--agents", "cursor")
        self.assertEqual(code, 0, err)
        self.assertIn(str(unmanaged), out)


if __name__ == "__main__":
    unittest.main()

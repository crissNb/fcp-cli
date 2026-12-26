"""A profile names the user's own media folders, and files in them are found by name."""

from __future__ import annotations

from contextlib import redirect_stdout
import io
import json
from pathlib import Path
import tempfile
import unittest

from helpers import project

from fcp_cli import profiles
from fcp_cli.cli import main
from fcp_cli.core.errors import NotFoundError
from fcp_cli.core.media import locate_media, media_files
from fcp_cli.ops.story_ops import plan_story


class MediaFolders(unittest.TestCase):
    def setUp(self) -> None:
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.dir = Path(tmp.name).resolve()
        for name in ("images/logo.png", "memes/2026/cat laughing.gif", "memes/cat.txt", "music/._calm song.mp3", "music/calm song.mp3", "music/old/logo.png"):
            f = self.dir / name
            f.parent.mkdir(parents=True, exist_ok=True)
            f.touch()
        base = profiles.load_profile("base")
        dirs = [str(self.dir / d) for d in ("images", "memes", "music", "not-connected")]
        self.profile = profiles.Profile("test", {**base.data, "assets": {"media_dirs": dirs}})

    def test_a_file_is_found_by_name_with_or_without_its_ending(self) -> None:
        with profiles.use(self.profile):
            self.assertEqual(locate_media("logo.png"), self.dir / "images/logo.png")  # the first folder wins
            self.assertEqual(locate_media("logo"), self.dir / "images/logo.png")
            self.assertEqual(locate_media("Cat Laughing"), self.dir / "memes/2026/cat laughing.gif")

    def test_a_real_path_wins_and_a_wrong_path_is_not_searched(self) -> None:
        real = self.dir / "music/old/logo.png"
        with profiles.use(self.profile):
            self.assertEqual(locate_media(real), real)
            with self.assertRaises(NotFoundError):
                locate_media("somewhere/logo.png")

    def test_an_unknown_name_suggests_close_ones(self) -> None:
        with profiles.use(self.profile), self.assertRaises(NotFoundError) as err:
            locate_media("cat laughin")
        self.assertIn("cat laughing.gif", err.exception.hint or "")

    def test_without_folders_nothing_changes(self) -> None:
        with profiles.use(profiles.load_profile("base")), self.assertRaises(NotFoundError):
            locate_media("logo.png")

    def test_a_storyboard_can_use_the_name(self) -> None:
        story = {"beats": [{"pause": 2, "show": {"op": "clip.card", "media": "logo"}}]}
        with profiles.use(self.profile), project(clips=0):
            plan = plan_story(story, folder=self.dir)
        self.assertIn(str(self.dir / "images/logo.png"), json.dumps(plan, default=str))

    def test_the_list_holds_media_only_and_can_be_searched(self) -> None:
        with profiles.use(self.profile):
            self.assertEqual([p.name for p in media_files()], ["logo.png", "cat laughing.gif", "calm song.mp3", "logo.png"])
        file = self.dir / "mine.json"
        file.write_text(json.dumps({"name": "mine", "assets": self.profile.data["assets"]}), encoding="utf-8")
        out = io.StringIO()
        with redirect_stdout(out):
            self.assertEqual(main(["--profile", str(file), "media", "find", "music song", "--json"]), 0)
        self.assertEqual([i["name"] for i in json.loads(out.getvalue())["items"]], ["calm song.mp3"])


if __name__ == "__main__":
    unittest.main()

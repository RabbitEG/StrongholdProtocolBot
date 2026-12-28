"""Exercise publication safeguards without using the production account or network."""
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch
from zipfile import ZipFile

from ops import sync_public as sync


class PublicMirrorTest(unittest.TestCase):
    def test_allowlist(self):
        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder).resolve()
            for path in ("private/github/rewrites.json", "data/knowledge.sqlite3", ".env", "tests/photo.png",
                         "docs/design/previews/help.png", "stronghold/module.py", "tests/test_ok.py"):
                dest = root / path
                dest.parent.mkdir(exist_ok=True, parents=True)
                dest.touch()
            self.assertEqual(set(sync.read_files(root, sync.RELEASE + sync.EXTRAS)),
                             {"stronghold/module.py", "tests/test_ok.py"})
            (root / "tests/test_link.py").symlink_to(root / ".env")
            with self.assertRaises(RuntimeError):
                sync.read_files(root, sync.EXTRAS)

    def test_redaction_is_limited_to_tests(self):
        files = {"tests/a.py": b"sample question"}
        sync.audit(files, {"sample question": "other wording"}, {"sample question"})
        self.assertEqual(files["tests/a.py"], b"other wording")
        with self.assertRaises(RuntimeError):
            sync.audit({"README.md": b"sample question"}, {"sample question": "ok"}, {"sample question"})

    def test_block_credentials(self):
        for sample in [b"sk-" + b"x" * 60, b"ONEBOT_API_TOKEN=abc", b"hello\0", b"private_account"]:
            with self.subTest(sample=sample[:2]), self.assertRaises(RuntimeError):
                sync.audit({".env.example": sample}, {}, {"private_account"})

    def test_publishing(self):
        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder).resolve()
            state = root / "private/github"
            state.mkdir(parents=True)
            remote = root / "test.git"
            mirror = root / "public"
            git = sync.git
            git(root, "init", "-q", "--bare", "-b", "main", str(remote))
            git(root, "clone", "-q", str(remote), str(mirror))
            (mirror / "previous").touch()
            git(mirror, "add", "previous")
            git(mirror, "-c", "user.name=test", "-c", "user.email=test@example.invalid",
                "commit", "-qm", "seed")
            git(mirror, "push", "-q", "origin", "main")

            def release(version):
                path = root / "private/releases" / version
                path.mkdir(parents=True)
                (root / "CHANGELOG.md").write_text(f"## {version} · test\n")
                with ZipFile(path / "source.zip", "w") as z:
                    z.write(root / "CHANGELOG.md", "CHANGELOG.md")

            with patch.multiple(sync, ROOT=root, STATE=state, MIRROR=mirror, REMOTE=str(remote)), \
                    patch.object(sync, "private_values", return_value=set()), patch.object(sync, "live"):
                release("v1.0.0")
                (root / "README.md").write_text("test")
                sync.sync(False)
                self.assertFalse((state / "published.json").exists())
                sync.sync(True)
                first = sync.clean()
                self.assertEqual(first, git(remote, "rev-parse", "refs/tags/v1.0.0"))
                sync.sync(True)
                self.assertEqual(first, sync.clean())
                release("v1.0.1")
                (root / "README.md").unlink()
                (root / "requirements.txt").touch()
                with self.assertRaises(RuntimeError):
                    sync.sync(True)
                (root / "requirements.txt").unlink()
                (mirror / "local-change").touch()
                with self.assertRaises(RuntimeError):
                    sync.sync(True)
                (mirror / "local-change").unlink()
                with patch.object(sync, "finish", side_effect=TimeoutError), self.assertRaises(TimeoutError):
                    sync.sync(True)
                sync.sync(True)
                self.assertEqual(sync.clean(), git(remote, "rev-parse", "refs/tags/v1.0.1"))
                self.assertFalse((mirror / "README.md").exists())
                self.assertTrue((mirror / "previous").exists())
                self.assertFalse((mirror / "private").exists())
                (root / "CHANGELOG.md").write_text("## v1.0.0 · rollback\n")
                sync.sync(True)
                self.assertEqual(git(remote, "rev-list", "--count", "main"), "3")

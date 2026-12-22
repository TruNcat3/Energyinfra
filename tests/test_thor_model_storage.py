import io
import json
import tempfile
import unittest
from contextlib import redirect_stdout
from pathlib import Path
from unittest.mock import patch

from scripts.active import thor_model_storage_v1 as storage


class ThorModelStorageTests(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        root = Path(temp.name)
        self.source = root / "archive" / "model.gguf"
        self.source.parent.mkdir()
        self.source.write_bytes(b"test weights")
        self.config = {
            "stage_root": root / "staged",
            "manifest": root / "manifest.json",
            "entries": [{"id": "test", "archive_path": self.source}],
        }
        self.dest = self.config["stage_root"] / "test" / self.source.name
        self.dest.parent.mkdir(parents=True)
        with redirect_stdout(io.StringIO()):
            storage.write_manifest(self.config)

    def stage(self):
        with redirect_stdout(io.StringIO()):
            storage.stage(self.config, "test")

    def test_symlink_is_replaced_without_changing_archive_or_frozen_identity(self):
        self.dest.symlink_to(self.source)
        before = self.dest.stat()
        with self.assertRaisesRegex(RuntimeError, "stage --model test"):
            storage.check_staged_model(self.dest)
        with patch.object(storage, "sha256", wraps=storage.sha256) as digest:
            self.stage()
            # Only the new local temporary file needs hashing.
            self.assertEqual(digest.call_count, 1)
            self.assertEqual(digest.call_args.args[0].parent, self.dest.parent)
        storage.check_staged_model(self.dest)
        self.assertFalse(self.dest.is_symlink())
        self.assertFalse(self.dest.samefile(self.source))
        self.assertEqual(self.source.stat().st_ino, before.st_ino)
        self.assertEqual(self.source.read_bytes(), b"test weights")
        self.assertEqual(self.dest.read_bytes(), self.source.read_bytes())
        self.assertEqual(self.dest.stat().st_mtime_ns, before.st_mtime_ns)
        with patch.object(storage, "atomic_copy") as copy:
            self.stage()
            copy.assert_not_called()

    def test_bad_copy_does_not_replace_link_or_leave_temp_files(self):
        self.dest.symlink_to(self.source)
        with patch.object(storage.shutil, "copy2", side_effect=lambda src, tmp: tmp.write_bytes(b"bad")):
            with self.assertRaisesRegex(RuntimeError, "checksum mismatch"):
                self.stage()
        self.assertTrue(self.dest.is_symlink())
        self.assertEqual(list(self.dest.parent.iterdir()), [self.dest])
        self.assertEqual(self.source.read_bytes(), b"test weights")

    def test_manifest_conflict_stops_before_copy(self):
        manifest = self.config["manifest"]
        data = json.loads(manifest.read_text())
        data["entries"][0]["archive"] = "/different/model.gguf"
        manifest.write_text(json.dumps(data))
        with self.assertRaisesRegex(RuntimeError, "manifest mismatch"):
            self.stage()
        self.assertFalse(self.dest.exists())

    def test_no_manifest_replaces_corrupt_file_of_same_length(self):
        self.config["manifest"].unlink()
        self.dest.write_bytes(b"x" * self.source.stat().st_size)
        self.stage()
        self.assertEqual(self.dest.read_bytes(), self.source.read_bytes())

    def test_network_directory_cannot_pass_as_local_staging(self):
        self.dest.write_bytes(b"test weights")
        with patch.object(storage.subprocess, "check_output", return_value="nfs4\n"):
            with self.assertRaisesRegex(RuntimeError, "nfs4"):
                storage.check_staged_model(self.dest)
            with self.assertRaisesRegex(RuntimeError, "nfs4"):
                self.stage()


if __name__ == "__main__":
    unittest.main()

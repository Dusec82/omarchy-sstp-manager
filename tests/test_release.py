"""Offline regression tests. No system files, live credentials or VPN required."""
import io
import os
from pathlib import Path
import sys
import tempfile
import unittest
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts"))
import backend
import chap_secrets as chap
import vpn_events


class ReleaseTests(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.directory = Path(temp.name)
        self.profile = self.directory / "work.json"

    def test_profile_file(self):
        old = self.directory / "work.tmp"
        old.write_text("untouched")
        backend.write_json(self.profile, {"name": "Work"})
        self.assertEqual(self.profile.stat().st_mode & 0o777, 0o600)
        self.assertEqual(old.read_text(), "untouched")
        link = self.directory / "link.json"
        link.symlink_to(self.profile)
        with self.assertRaises(OSError):
            backend.read_profile(link)
        self.profile.chmod(0o644)
        with self.assertRaises(ValueError):
            backend.read_profile(self.profile)

    def test_migration_rollback(self):
        backend.write_json(self.profile, {"password": "sample"})
        with patch.object(backend, "require_secret_helper"), patch.object(backend, "keyring", return_value="wrong") as store:
            with self.assertRaises(RuntimeError):
                backend.migrate(self.profile)
            self.assertEqual(store.call_args.args[0], "clear")
        self.assertEqual(backend.read_profile(self.profile), {"password": "sample"})

    def test_exact_profile_cleanup(self):
        lines = [chap.MARKER + "sstpm-1000-work-" + "a"*24, "first",
                 chap.MARKER + "sstpm-1000-work-2-" + "b"*24, "second"]
        with patch.object(chap, "LOCK", self.directory / "lock"), patch.object(chap, "_read_lines", return_value=lines), \
                patch.object(chap, "_write_lines") as write, patch.object(chap.os, "fstat") as info:
            info.return_value.st_uid = 0
            info.return_value.st_mode = 0o100600
            chap.remove_profile_secrets(1000, "work")
            write.assert_called_once_with(lines[2:])

    def test_event_privacy(self):
        log = self.directory / "log"
        with log.open("wb") as stream:
            vpn_events.filter_stream(io.BytesIO(b"CHAP authentication failed private-sample\n"), stream.fileno(), "demo")
        self.assertNotIn("private-sample", log.read_text())
        self.assertEqual(vpn_events.read_log(log)[0]["event"], "authFailed")


if __name__ == "__main__":
    unittest.main()

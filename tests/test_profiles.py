"""Profile transfer and reconnect tests without desktop or VPN access."""
from contextlib import redirect_stdout
import io
import json
import os
from pathlib import Path
import sys
import tempfile
import unittest
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts"))
import backend


class ProfileTests(unittest.TestCase):
    def setUp(self):
        directory = tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        base = Path(directory.name)
        self.root = base
        self.profiles = base / "profiles"
        self.profiles.mkdir()
        self.bundle = base / "profile archive.json"
        self.path = self.profiles / "work.json"
        self.sample = {"name": "Офис", "server": "vpn.example.org", "username": "demo",
                       "routes": ["10.0.0.0/8"], "dnsServers": ["10.0.0.1"],
                       "dnsDomains": ["example.org"], "secretId": "a" * 32}
        self.state = base / f"{os.getuid()}.json"
        self.patch = patch.multiple(backend, BASE=base, PROFILES=self.profiles, RUNTIME=base,
                                    QUICK=base / "quick.py", GRANTS=base)
        self.patch.start()
        self.addCleanup(self.patch.stop)
        backend.write_json(self.path, self.sample)

    def transfer(self, command):
        return backend.transfer_profiles(command, str(self.bundle))

    def test_round_trip(self):
        backend.write_json(self.profiles / "two.json", dict(self.sample, name="Lab", password="do-not-export",
                                                           quick=True, autoReconnect=True, routeMode="full"))
        self.assertEqual(self.transfer("export")["count"], 2)
        self.assertEqual(self.bundle.stat().st_mode & 0o777, 0o600)
        content = self.bundle.read_text()
        for forbidden in ("do-not-export", "password", "secretId", "a" * 32, "quick", "autoReconnect"):
            self.assertNotIn(forbidden, content)
        with self.assertRaises(FileExistsError):
            self.transfer("export")
        fresh = self.root / "new"
        fresh.mkdir()
        with patch.object(backend, "PROFILES", fresh):
            self.assertEqual(self.transfer("import"), {"count": 2, "skipped": 0})
            self.assertEqual(self.transfer("import"), {"count": 0, "skipped": 2})
            rows = {r["name"]: r for r in map(backend.read_profile, fresh.glob("*.json"))}
            for k in ("routes", "dnsServers", "dnsDomains", "username"):
                self.assertEqual(rows["Офис"][k], self.sample[k])
            self.assertEqual(rows["Lab"]["routeMode"], "full")
        self.assertEqual(self.transfer("import")["skipped"], 2)
        self.assertEqual(backend.read_profile(self.path), self.sample)

    def test_reject_whole_import(self):
        self.transfer("export")
        item = json.loads(self.bundle.read_text())["profiles"][0]
        for field in ({"password": "no"}, {"secretId": "0"*32}, {"id": "../test"}, {"routes": ["0.0.0.0/0"]},
                      {"pppOptions": ["unsupported"]}, {"certWarn": "false"}):
            self.bundle.write_text(json.dumps({"format": backend.BUNDLE_VERSION,
                                               "profiles": [dict(item, name="new"), dict(item, **field)]}))
            with self.assertRaises(ValueError):
                self.transfer("import")
            self.assertEqual(list(self.profiles.iterdir()), [self.path])

    def approve(self):
        backend.QUICK.touch()
        grant = self.root / f"{os.getuid()}-work.v2"
        grant.touch()
        stamp = self.path.stat().st_ctime_ns
        os.utime(grant, ns=(stamp, stamp))

    def test_opt_in_and_revision(self):
        self.assertFalse(backend.retry_enabled(self.path))
        with self.assertRaises(ValueError):
            backend.set_retry(self.path, True)
        self.approve()
        self.assertFalse(backend.retry_enabled(self.path))
        backend.set_retry(self.path, True)
        self.assertTrue(backend.approved(self.path))
        self.assertTrue(backend.retry_enabled(self.path))
        backend.set_retry(self.path, False)
        self.assertFalse(backend.retry_enabled(self.path))
        backend.set_retry(self.path, True)
        backend.write_json(self.path, dict(self.sample, name="Edited"))
        self.assertFalse(backend.retry_enabled(self.path))

    def test_retry_guards(self):
        self.approve()
        backend.set_retry(self.path, True)
        for state in ({"state": "disconnected"}, {"state": "connecting", "profileId": "other"}):
            backend.write_json(self.state, state)
            self.assertFalse(backend.can_retry(self.path))
        backend.write_json(self.state, {"state": "connecting", "profileId": "work"})
        self.assertTrue(backend.can_retry(self.path))
        pid = self.root / f"{os.getuid()}.pid"
        pid.write_text(str(os.getpid()))
        self.assertFalse(backend.can_retry(self.path))
        pid.unlink()
        with patch.object(sys, "argv", ["backend", "retry", "work"]), \
                patch.object(backend, "credential_input", return_value="sample"), \
                patch.object(backend.subprocess, "run") as process, redirect_stdout(io.StringIO()):
            process.return_value.returncode = 0
            backend.run()
            self.assertEqual(process.call_args.args[0][-3:], [str(backend.QUICK), "connect", "work"])
            backend.set_retry(self.path, False)
            with self.assertRaises(SystemExit) as stopped:
                backend.run()
            self.assertEqual(stopped.exception.code, 3)
            process.assert_called_once()

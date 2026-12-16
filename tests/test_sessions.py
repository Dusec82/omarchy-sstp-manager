"""Run real competing helper processes with isolated state and a fake SSTP client."""
from concurrent.futures import ProcessPoolExecutor
from contextlib import redirect_stdout
import hashlib
import importlib.util
import io
import json
import multiprocessing
import os
from pathlib import Path
import sys
import tempfile
import time
from types import SimpleNamespace
import unittest
from unittest.mock import patch

SCRIPTS = Path(__file__).resolve().parents[1] / "scripts"
sys.path.insert(0, str(SCRIPTS))
import privileged as helper
from vpn_session import session_lock

UID = 1010


def invoke(directory, op, profile, quick=True, fail_pid=False):
    user = SimpleNamespace(pw_uid=UID, pw_gid=UID)
    raw = json.dumps(dict(server="vpn.example.org", username="test", secretId="a"*32,
                          routes=["10.0.0.0/8"])).encode()
    digest = hashlib.sha256(raw).digest()
    snapshot = (raw, digest, 0)
    live = directory / "live"
    starts = directory / "starts"

    def start(*args, **kwargs):
        with starts.open("a") as out:
            out.write(profile + "\n")
        live.touch()
        time.sleep(0.1)
        return SimpleNamespace(pid=4321, poll=lambda: None, wait=lambda: None)

    publish = helper.publish

    def write(path, value):
        if fail_pid and path.suffix == ".pid":
            raise OSError("simulated write failure")
        publish(path, value)

    def exists(path):
        return str(path) == "/usr/bin/pppd" or path.exists()

    # All changes below occur in an isolated worker process.
    with patch.object(helper, "os", SimpleNamespace(**vars(os))) as api, patch.object(helper, "pwd") as accounts, \
            patch.object(helper, "subprocess") as processes, patch.object(Path, "is_file", exists), \
            patch.object(sys, "argv", ["helper", op, profile]), redirect_stdout(io.StringIO()):
        api.geteuid = lambda: 0
        api.environ = {"PKEXEC_UID": str(UID)}
        api.killpg = lambda pid, sig: live.unlink()
        accounts.getpwuid.return_value = user
        processes.Popen.side_effect = start
        helper.STATE_DIR = helper.GRANTS = directory
        helper.ROUTE_STATE_DIR = directory / "routes"
        helper.read_snapshot = lambda *_: snapshot
        helper.read_vpn_secret = lambda _: "sample"
        helper.managed_process = lambda pid: pid == 4321 and live.exists()
        helper.publish = write
        helper.filtered_output = lambda *_: SimpleNamespace(stdin=io.BytesIO())
        helper.open_log = lambda _: os.open(os.devnull, os.O_WRONLY)
        helper.emit = helper.remove_profile_secrets = helper.remove_secret = helper.install_secret = lambda *_: None
        try:
            helper.main(quick=quick)
        except (RuntimeError, OSError) as exc:
            return str(exc)
    return "ok"


class SessionTests(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name) / "state"
        self.root.mkdir()
        self.pid = self.root / f"{UID}.pid"
        self.state = self.root / f"{UID}.json"
        raw = json.dumps(dict(server="vpn.example.org", username="test", secretId="a"*32,
                              routes=["10.0.0.0/8"])).encode()
        digest = hashlib.sha256(raw).digest()
        for profile in ("office", "lab"):
            (self.root / f"{UID}-{profile}.v2").write_bytes(digest + hashlib.sha256(digest + b"sample").digest())
        self.pool = ProcessPoolExecutor(4, mp_context=multiprocessing.get_context("spawn"), max_tasks_per_child=1)
        self.addCleanup(self.pool.shutdown)

    def test_competing_connects(self):
        requests = [self.pool.submit(invoke, self.root, "connect", name, quick)
                    for name, quick in [("office", True), ("lab", True), ("office", False), ("lab", True)]]
        results = [r.result(timeout=10) for r in requests]
        self.assertEqual(results.count("ok"), 1, results)
        self.assertEqual(results.count("A connection is already starting or active"), 3)
        status = json.loads(self.state.read_text())
        self.assertEqual((self.root / "starts").read_text().splitlines(), [status["profileId"]])
        self.assertEqual(status["pid"], int(self.pid.read_text()))
        self.assertEqual(self.pool.submit(invoke, self.root, "disconnect", status["profileId"]).result(10), "ok")
        self.assertFalse(self.pid.exists())
        self.assertFalse((self.root / "live").exists())

    def test_wrong_profile_cannot_disconnect(self):
        self.assertEqual(self.pool.submit(invoke, self.root, "connect", "office").result(10), "ok")
        result = self.pool.submit(invoke, self.root, "disconnect", "lab").result(10)
        self.assertIn("does not match", result)
        self.assertTrue((self.root / "live").exists())
        self.assertEqual(int(self.pid.read_text()), 4321)
        self.assertEqual(json.loads(self.state.read_text())["profileId"], "office")

    def test_disconnect_during_startup(self):
        start = self.pool.submit(invoke, self.root, "connect", "office")
        deadline = time.monotonic() + 5
        while not (self.root / "live").exists() and time.monotonic() < deadline:
            time.sleep(0.01)
        stop = self.pool.submit(invoke, self.root, "disconnect", "office")
        self.assertEqual(start.result(10), "ok")
        self.assertEqual(stop.result(10), "ok")
        self.assertEqual(json.loads(self.state.read_text())["state"], "disconnected")
        self.assertFalse(self.pid.exists())
        self.assertFalse((self.root / "live").exists())

    def test_failed_publication(self):
        result = self.pool.submit(invoke, self.root, "connect", "office", True, True).result(10)
        self.assertEqual(result, "simulated write failure")
        for path in (self.pid, self.state, self.root / "live"):
            self.assertFalse(path.exists())

    def test_symlink_rejected(self):
        (self.root / f"{UID}.lock").symlink_to(self.root / "other")
        with self.assertRaises(OSError):
            with session_lock(self.root, UID):
                self.fail("unsafe lock accepted")

    def test_late_hook(self):
        spec = importlib.util.spec_from_file_location("hook", SCRIPTS / "route-hook.py")
        hook = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(hook)
        old = dict(uid=UID, profileId="office", session="old", installed=["10.0.0.0/8"])
        with patch.object(hook, "STATE_DIR", self.root), patch.object(hook, "read_state", return_value=old), \
                patch.object(hook, "read_runtime", return_value=dict(profileId="office", session="new")), \
                patch.object(hook, "remove_secret") as cleanup, patch.object(hook, "route_command") as route, \
                patch.object(hook, "publish") as write, patch.object(hook, "revert_dns") as dns:
            for mode in ("up", "down"):
                hook.handle_locked(UID, "office", mode, "ppp0", "previous")
            cleanup.assert_called_once_with("previous")
            route.assert_not_called()
            dns.assert_not_called()
            write.assert_not_called()

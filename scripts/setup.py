#!/usr/bin/python3 -I
"""Inspect the desktop session as the user. Modify system files only on request."""
import json
import os
from pathlib import Path
import re
import stat
import subprocess
import sys
import tempfile

ROOT = Path(__file__).resolve().parent.parent
LIB = Path("/usr/lib/omarchy-sstp-manager")
GRANTS = Path("/var/lib/omarchy-sstp-manager/approvals")
FILES = (
    ("helper", "scripts/vpn_session.py", LIB / "vpn_session.py", 0o644),
    ("helper", "scripts/vpn_events.py", LIB / "vpn_events.py", 0o644),
    ("helper", "scripts/chap_secrets.py", LIB / "chap_secrets.py", 0o644),
    ("helper", "scripts/privileged.py", LIB / "privileged.py", 0o755),
    ("helper", "scripts/quick.py", LIB / "quick.py", 0o755),
    ("hooks", "scripts/route-hook.py", LIB / "route-hook.py", 0o755),
    ("hooks", "scripts/route-up.sh", Path("/etc/ppp/ip-up.d/95-sstp-manager-routes.sh"), 0o755),
    ("hooks", "scripts/route-down.sh", Path("/etc/ppp/ip-down.d/95-sstp-manager-routes.sh"), 0o755),
    ("policy", "polkit/50-sstp-manager.rules", Path("/usr/share/polkit-1/rules.d/50-sstp-manager.rules"), 0o644),
    ("policy", "polkit/org.dusec.sstp-manager.policy", Path("/usr/share/polkit-1/actions/org.dusec.sstp-manager.policy"), 0o644),
)
SYSTEM_UID = Path("/usr/bin/python3").stat().st_uid
PACKAGES = {"sstp-client": "sstpc", "ppp": "pppd", "libsecret": "secret-tool"}


def query(*args):
    try:
        result = subprocess.run(args, capture_output=True, text=True, timeout=3)
        return result.stdout.strip()
    except (OSError, subprocess.TimeoutExpired):
        return ""


def packages():
    versions = dict(line.split(maxsplit=1) for line in
                    query("/usr/bin/pacman", "-Q", *PACKAGES, "python").splitlines())
    missing = [name for name, tool in PACKAGES.items()
               if not os.access("/usr/bin/" + tool, os.X_OK)]
    return versions, missing


def source(relative):
    path = ROOT / relative
    if path.resolve() != path or not path.is_file():
        raise ValueError(f"Invalid source: {relative}")
    return path.read_bytes()


def file_state(path, data, mode):
    try:
        info = path.lstat()
    except FileNotFoundError:
        return "missing"
    if not stat.S_ISREG(info.st_mode):
        raise ValueError(f"Unexpected system file: {path}")
    if (info.st_uid != SYSTEM_UID or
            stat.S_IMODE(info.st_mode) != mode or path.read_bytes() != data):
        return "outdated"
    return "ready"


def check():
    versions, missing = packages()
    groups = {}
    installed = False
    for group, relative, path, mode in FILES:
        status = file_state(path, source(relative), mode)
        installed |= status != "missing"
        groups.setdefault(group, []).append(status)
    if not GRANTS.is_dir():
        groups["helper"].append("missing")
    elif GRANTS.is_symlink() or GRANTS.stat().st_uid != SYSTEM_UID or stat.S_IMODE(GRANTS.stat().st_mode) != 0o711:
        groups["helper"].append("outdated")
    states = {key: ("ready" if all(v == "ready" for v in values) else
                    "missing" if all(v == "missing" for v in values) else "outdated")
              for key, values in groups.items()}
    locked = query("/usr/bin/busctl", "--user", "--timeout=2s", "get-property",
                   "org.freedesktop.secrets", "/org/freedesktop/secrets/aliases/default",
                   "org.freedesktop.Secret.Collection", "Locked")
    return dict(versions=versions, missing=missing, installed=installed, groups=states,
                needsSetup=bool(missing) or any(v != "ready" for v in states.values()),
                secrets={"b false": "ready", "b true": "locked"}.get(locked, "unavailable"),
                resolved=query("/usr/bin/systemctl", "is-active", "systemd-resolved") == "active",
                pkexec=os.access("/usr/bin/pkexec", os.X_OK))


def require_idle():
    for path in Path("/run/omarchy-sstp-manager").glob("*.pid"):
        pid = path.read_text().strip()
        if pid.isdigit() and Path("/proc", pid).exists():
            raise RuntimeError("Disconnect SSTP Manager VPN sessions first.")


def install():
    files = [(path, source(relative), mode) for _, relative, path, mode in FILES]
    _, missing = packages()
    if missing:
        subprocess.run(["/usr/bin/pacman", "-S", "--needed", "--noconfirm", *missing], check=True)
        _, missing = packages()
        if missing:
            raise RuntimeError("Missing tools. Reinstall: " + " ".join(missing))
    require_idle()
    GRANTS.mkdir(mode=0o711, parents=True, exist_ok=True)
    if GRANTS.stat().st_uid != SYSTEM_UID:
        raise ValueError(f"Unexpected owner: {GRANTS}")
    GRANTS.chmod(0o711)
    for path, data, mode in files:
        if file_state(path, data, mode) == "ready":
            continue
        path.parent.mkdir(parents=True, exist_ok=True)
        with tempfile.NamedTemporaryFile(dir=path.parent, delete=False) as tmp:
            try:
                tmp.write(data)
                tmp.flush()
                os.fchmod(tmp.fileno(), mode)
                os.replace(tmp.name, path)
            finally:
                Path(tmp.name).unlink(missing_ok=True)
        print("Installed", path)


def uninstall():
    for _, _, path, _ in reversed(FILES):
        path.unlink(missing_ok=True)
    if GRANTS.is_dir():
        for path in GRANTS.iterdir():
            if re.fullmatch(r"[0-9]+-[A-Za-z0-9_-]{1,48}(?:\.v[12])?", path.name) and path.is_file():
                path.unlink()
    cache = LIB / "__pycache__"
    if cache.is_dir() and not cache.is_symlink():
        for path in cache.iterdir():
            if re.fullmatch(r"(?:privileged|chap_secrets|vpn_events|vpn_session)\.cpython-[0-9]+\.pyc", path.name) and path.is_file():
                path.unlink()
    for path in (GRANTS, GRANTS.parent, cache, LIB):
        if not path.is_symlink() and path.is_dir() and not any(path.iterdir()):
            path.rmdir()
    print("System components removed. Profiles and keyring entries preserved.")


def main():
    if sys.argv[1:] == ["check"]:
        print(json.dumps(check()))
        return
    if sys.argv[1:] not in (["install"], ["uninstall"]) or os.geteuid() != 0:
        raise RuntimeError("Use check, or run install/uninstall as root.")
    os.umask(0o022)
    for path in [GRANTS, *(entry[2] for entry in FILES)]:
        if path.resolve() != path:
            raise ValueError(f"Unexpected symbolic link: {path}")
    require_idle()
    if sys.argv[1] == "install":
        install()
    else:
        uninstall()


if __name__ == "__main__":
    try:
        main()
    except (OSError, RuntimeError, ValueError, subprocess.SubprocessError) as error:
        sys.exit(str(error))

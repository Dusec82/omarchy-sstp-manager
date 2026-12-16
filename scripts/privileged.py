#!/usr/bin/env python3
"""Root helper. Install as /usr/lib/omarchy-sstp-manager/privileged.py."""
import hashlib
import stat
import tempfile
import ipaddress
import json
import os
import pwd
import re
import secrets
import signal
import subprocess
import sys
import time
from pathlib import Path
from vpn_session import publish, session_lock
from vpn_events import emit, open_log, record
from chap_secrets import install_secret, remove_profile_secrets, remove_secret

ID_RE = re.compile(r"^[A-Za-z0-9_-]{1,48}$")
STATE_DIR = Path("/run/omarchy-sstp-manager")
ROUTE_STATE_DIR = STATE_DIR / "routes"
ROUTE_TOKEN_RE = re.compile(r"^sstpm-([0-9]+)-([A-Za-z0-9_-]{1,48})-([a-f0-9]{24})$")
ALLOWED_PPP = {"require-mschap-v2", "refuse-eap", "usepeerdns", "defaultroute", "nodefaultroute", "noauth", "noipdefault", "noccp"}


def managed_process(pid):
    try:
        if os.getpgid(pid) != pid:
            return False
        with open("/proc/%d/cmdline" % pid, "rb") as stream:
            return stream.read(4096).split(b"\0", 1)[0] == b"/usr/bin/sstpc"
    except (FileNotFoundError, ProcessLookupError, PermissionError):
        return False


def normalized_routes(value):
    if not isinstance(value, list) or len(value) > 32:
        raise RuntimeError("Split routes must be a list of at most 32 CIDR networks")
    routes = []
    for route in value:
        if not isinstance(route, str) or "/" not in route.strip():
            raise RuntimeError("Split routes must use CIDR notation, such as 192.168.1.0/24")
        try:
            network = ipaddress.ip_network(route.strip(), strict=False)
        except ValueError as error:
            raise RuntimeError("Invalid split route: " + str(route)) from error
        if network.prefixlen == 0:
            raise RuntimeError("A /0 route would replace the default route; use full-tunnel mode instead")
        routes.append(str(network))
    return list(dict.fromkeys(routes))


def normalized_dns(profile):
    servers = profile.get("dnsServers", [])
    domains = profile.get("dnsDomains", [])
    if not isinstance(servers, list) or len(servers) > 8:
        raise RuntimeError("Corporate DNS servers must contain at most 8 IP addresses")
    if not isinstance(domains, list) or len(domains) > 32:
        raise RuntimeError("DNS routing domains must contain at most 32 domains")
    clean_servers = []
    for server in servers:
        try:
            clean_servers.append(str(ipaddress.ip_address(str(server).strip())))
        except ValueError as error:
            raise RuntimeError("Corporate DNS servers must be IPv4 or IPv6 addresses") from error
    clean_domains = []
    for domain in domains:
        normalized = str(domain).strip().lower().removeprefix("~").rstrip(".")
        if len(normalized) > 253 or not re.fullmatch(r"(?=.{1,253}$)(?:[a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?\.)+[a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?", normalized):
            raise RuntimeError("Invalid DNS routing domain: " + str(domain))
        clean_domains.append(normalized)
    clean_servers = list(dict.fromkeys(clean_servers))
    clean_domains = list(dict.fromkeys(clean_domains))
    if bool(clean_servers) != bool(clean_domains):
        raise RuntimeError("Set both corporate DNS servers and DNS routing domains, or leave both empty")
    return clean_servers, clean_domains


def write_route_state(path, value):
    temporary = path.with_suffix(".tmp")
    fd = os.open(temporary, os.O_WRONLY | os.O_CREAT | os.O_TRUNC | getattr(os, "O_NOFOLLOW", 0), 0o600)
    with os.fdopen(fd, "w", encoding="utf-8") as stream:
        json.dump(value, stream)
        stream.flush()
        os.fsync(stream.fileno())
    os.replace(temporary, path)
    os.chmod(path, 0o600)


GRANTS = Path("/var/lib/omarchy-sstp-manager/approvals")


def approve(path, digest, timestamp):
    # The timestamp is a public UI hint. Only root can read or replace the digest.
    with tempfile.NamedTemporaryFile(dir=GRANTS, delete=False) as stream:
        temp = Path(stream.name)
        stream.write(digest)
    try:
        os.utime(temp, ns=(timestamp, timestamp))
        os.replace(temp, path)
    finally:
        temp.unlink(missing_ok=True)


def read_snapshot(user, ident):
    uid = user.pw_uid
    config = Path(user.pw_dir) / ".config/omarchy/sstp-manager/profiles" / (ident + ".json")
    # Resolve the caller-controlled path with the caller's filesystem permissions.
    os.setgroups([])
    os.setegid(user.pw_gid)
    os.seteuid(uid)
    try:
        fd_config = os.open(config, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK | os.O_NOCTTY)
    finally:
        os.seteuid(0)
        os.setegid(0)
    st = os.fstat(fd_config)
    if not stat.S_ISREG(st.st_mode) or st.st_uid != uid or st.st_mode & 0o077:
        os.close(fd_config)
        raise RuntimeError("Profile must be owned by the caller and have mode 0600")
    with os.fdopen(fd_config, "rb") as stream:
        raw = stream.read(65537)
    if len(raw) > 65536:
        raise RuntimeError("Profile is too large")
    # Btrfs subvolume device numbers can change across boots. Bind the
    # approval to the caller, profile ID, file revision and exact contents.
    fingerprint = ("sstp-v2:%d:%s:%d:%d:" % (uid, ident, st.st_ino, st.st_ctime_ns)).encode()
    digest = hashlib.sha256(fingerprint + raw).digest()
    return raw, digest, st.st_ctime_ns


def read_vpn_secret(raw):
    # Read a bounded message from the user's backend, never argv or the environment.
    try:
        line = sys.stdin.buffer.readline(16385)
        if len(line) > 16384 or not line.endswith(b"\n"):
            raise ValueError
        packet = json.loads(line)
        if not isinstance(packet, list) or len(packet) != 2 or not isinstance(packet[1], str):
            raise ValueError
    except (ValueError, UnicodeError, RecursionError):
        raise RuntimeError("Invalid VPN credential input") from None
    if packet[0] != hashlib.sha256(raw).hexdigest():
        raise RuntimeError("Profile changed during connection. Try again.")
    return packet[1]


def filtered_output(user, session, fd):
    # Drop privileges before consuming client diagnostics. No credential input is inherited.
    return subprocess.Popen(
        ["/usr/bin/python3", "-I", "/usr/lib/omarchy-sstp-manager/vpn_events.py", session],
        stdin=subprocess.PIPE, stdout=fd, stderr=subprocess.DEVNULL, user=user.pw_uid,
        group=user.pw_gid, extra_groups=[], start_new_session=True, cwd="/")


def main(quick=False):
    if os.geteuid() != 0 or len(sys.argv) != 3:
        raise RuntimeError("This helper must be run through pkexec")
    uid = int(os.environ.get("PKEXEC_UID", "-1"))
    user = pwd.getpwuid(uid)
    op, ident = sys.argv[1], sys.argv[2]
    operations = ("connect", "disconnect", "revoke") if quick else ("connect", "disconnect", "test", "approve")
    if uid <= 0 or op not in operations or not ID_RE.fullmatch(ident):
        raise RuntimeError("Unsupported operation or profile id")
    if quick and op != "revoke" and not (GRANTS / f"{uid}-{ident}.v2").is_file():
        raise RuntimeError("Passwordless access has not been approved for this profile")
    # Do not let a caller stall the session lock by withholding stdin.
    secret = None
    if op in ("connect", "test", "approve"):
        raw, _, _ = read_snapshot(user, ident)
        secret = read_vpn_secret(raw)
        expected = hashlib.sha256(raw).digest()
    else:
        expected = None
    with session_lock(STATE_DIR, uid):
        run_locked(user, op, ident, quick, secret, expected)


def run_locked(user, op, ident, quick, secret, expected):
    uid = user.pw_uid
    grant = GRANTS / ("%d-%s.v2" % (uid, ident))
    if op == "revoke":
        grant.unlink(missing_ok=True)
        grant.with_suffix("").unlink(missing_ok=True)
        return
    if quick and not grant.is_file():
        raise RuntimeError("Passwordless access has not been approved for this profile")
    if quick or op != "disconnect":
        raw, digest, timestamp = read_snapshot(user, ident)
        if expected is not None and hashlib.sha256(raw).digest() != expected:
            raise RuntimeError("Profile changed during connection. Try again.")
        authorized = grant.read_bytes() if quick else b""
        if quick and not secrets.compare_digest(authorized[:32], digest):
            raise RuntimeError("Profile changed. Approve passwordless access again")
    pid_file = STATE_DIR / (str(uid) + ".pid")
    state_file = STATE_DIR / (str(uid) + ".json")
    if op == "disconnect":
        try:
            current = json.loads(state_file.read_text())
        except FileNotFoundError:
            current = {}
        if quick and current.get("profileId") != ident:
            raise RuntimeError("The active VPN does not match the approved profile")
        session = current.get("session", "")
        emit(uid, session, "disconnect")
        try:
            pid = int(pid_file.read_text().strip())
            if managed_process(pid):
                os.killpg(pid, signal.SIGTERM)
                deadline = time.monotonic() + 3
                while managed_process(pid):
                    if time.monotonic() >= deadline:
                        raise RuntimeError("VPN is still stopping. Try disconnecting again.")
                    time.sleep(0.05)
        except (FileNotFoundError, ProcessLookupError):
            pass
        pid_file.unlink(missing_ok=True)
        publish(state_file, {"state": "disconnected", "session": session, "profileId": "", "profileName": "",
                             "ip": "", "pppInterface": "", "since": 0, "message": ""})
        remove_profile_secrets(uid, current.get("profileId") or ident)
        emit(uid, session, "stopSent", "", "INFO", True)
        print("Disconnected")
        return
    if not Path("/usr/bin/pppd").is_file():
        raise RuntimeError("ppp is required; install it with: sudo pacman -S ppp")
    profile = json.loads(raw)
    if not isinstance(profile, dict):
        raise RuntimeError("Invalid profile format")
    route_mode = profile.get("routeMode", "split")
    if route_mode not in ("split", "full"):
        raise RuntimeError("Invalid route mode")
    routes = normalized_routes(profile.get("routes", [])) if route_mode == "split" else []
    dns_servers, dns_domains = normalized_dns(profile)
    if route_mode == "split" and not routes:
        raise RuntimeError("Add at least one work network for split tunneling, or enable full-tunnel mode")
    host = str(profile.get("server", ""))
    name = str(profile.get("username", ""))
    if not re.fullmatch(r"[a-f0-9]{32}", str(profile.get("secretId", ""))) or "password" in profile:
        raise RuntimeError("Migrate the profile to Secret Service using the updated SSTP Manager")
    if not host or len(host) > 253 or not re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9.:%_-]*", host):
        raise RuntimeError("Invalid server")
    if not name or len(name) > 256 or any(c in name for c in "\n\r\x00"):
        raise RuntimeError("Invalid username")
    if not secret or len(secret) > 1024 or any(c in secret for c in "\n\r\x00"):
        raise RuntimeError("Password is required")
    # Disconnect needs only the approved profile, even when the keyring is locked.
    proof = hashlib.sha256(digest + secret.encode("utf-8")).digest()
    if quick and not secrets.compare_digest(authorized[32:], proof):
        raise RuntimeError("VPN password changed. Approve passwordless access again")
    if int(profile.get("port", 443)) != 443:
        raise RuntimeError("This sstpc build exposes no custom port option; use port 443")
    args = ["/usr/bin/sstpc", "--log-stderr"]
    args.extend(["--log-level", "4" if profile.get("debugLogging") is True else "3"])
    if profile.get("tlsExt") is True:
        args.append("--tls-ext")
    if profile.get("certWarn") is True:
        args.append("--cert-warn")
    ca = str(profile.get("caCert", ""))
    if ca and (quick or op == "approve"):
        raise RuntimeError("Passwordless access does not support custom CA files")
    if ca:
        if not ca.startswith("/") or ".." in Path(ca).parts:
            raise RuntimeError("Invalid CA path")
        args.extend(["--ca-cert", ca])
    proxy = str(profile.get("proxy", ""))
    if proxy:
        if not re.fullmatch(r"https?://[A-Za-z0-9._:-]+(?::[0-9]{1,5})?", proxy):
            raise RuntimeError("Invalid proxy")
        args.extend(["--proxy", proxy])
    if profile.get("saveServerRoute", True) is True:
        args.append("--save-server-route")
    args.append(host)
    route_token = "sstpm-%d-%s-%s" % (uid, ident, secrets.token_hex(12))
    args.extend(["name", name, "remotename", route_token])
    opts = profile.get("pppOptions", []) if isinstance(profile.get("pppOptions", []), list) else []
    for option in opts:
        if option in ALLOWED_PPP:
            args.append(option)
        elif isinstance(option, str) and re.fullmatch(r"mtu=(?:[0-9]{3,4})", option) and 576 <= int(option.split("=", 1)[1]) <= 1500:
            args.extend(["mtu", option.split("=", 1)[1]])
    # Client mode must not require the VPN peer to authenticate itself over PPP.
    # Server identity is checked by SSTP's TLS certificate validation.
    args.append("noauth")
    if profile.get("debugLogging") is True:
        args.extend(["debug", "logfd", "2"])
    args.append("nodetach")
    if route_mode == "full":
        args.append("defaultroute")
    else:
        args.append("nodefaultroute")
    if op == "approve":
        approve(grant, digest + proof, timestamp)
        grant.with_suffix("").unlink(missing_ok=True)
        return
    if pid_file.exists():
        existing_pid = int(pid_file.read_text().strip())
        if managed_process(existing_pid):
            raise RuntimeError("A connection is already starting or active")
        pid_file.unlink(missing_ok=True)
    session = secrets.token_hex(6)
    fd = open_log(uid)
    record(fd, session, "testStart" if op == "test" else "start", ident)
    record(fd, session, "fullMode" if route_mode == "full" and op != "test" else "splitMode", "", "INFO", True)
    if op == "test":
        try:
            install_secret(route_token, name, secret)
            test_args = [arg for arg in args if arg != "defaultroute"]
            if "nodefaultroute" not in test_args:
                test_args.append("nodefaultroute")
            logger = filtered_output(user, session, fd)
            with logger.stdin:
                completed = subprocess.run(["/usr/bin/timeout", "12"] + test_args, stdin=subprocess.DEVNULL, stdout=logger.stdin, stderr=subprocess.STDOUT, timeout=15, check=False, start_new_session=True)
            code = completed.returncode
            record(fd, session, "testActive" if code == 124 else "testDone" if code == 0 else "testFail",
                   code, "INFO" if code in (0, 124) else "ERROR")
            print("SSTP stayed active for 12 seconds; inspect the log for PPP details" if completed.returncode == 124 else "SSTP test completed" if completed.returncode == 0 else "SSTP test failed; see log")
        finally:
            remove_secret(route_token)
            os.close(fd)
        return
    ROUTE_STATE_DIR.mkdir(mode=0o700, parents=True, exist_ok=True)
    os.chmod(ROUTE_STATE_DIR, 0o700)
    args.extend(["ipparam", route_token])
    route_state = ROUTE_STATE_DIR / (route_token + ".json")
    write_route_state(route_state, {
        "uid": uid,
        "session": session,
        "profileId": ident,
        "routeMode": route_mode,
        "routes": routes,
        "dnsServers": dns_servers,
        "dnsDomains": dns_domains,
        "interface": "",
        "installed": [],
        "errors": [],
        "dnsErrors": [],
    })
    child = None
    try:
        install_secret(route_token, name, secret)
        logger = filtered_output(user, session, fd)
        with logger.stdin:
            child = subprocess.Popen(args, stdin=subprocess.DEVNULL, stdout=logger.stdin,
                                     stderr=subprocess.STDOUT, start_new_session=True, close_fds=True)
        record(fd, session, "spawn", child.pid, "INFO", True)
        publish(state_file, {
            "session": session, "pid": child.pid, "state": "connecting", "profileId": ident,
            "profileName": str(profile.get("name", "SSTP"))[:80], "ip": "", "pppInterface": "",
            "routeMode": route_mode, "splitRoutes": routes, "installedRoutes": [], "routeErrors": [],
            "dnsServers": dns_servers, "dnsDomains": dns_domains, "dnsErrors": [],
            "since": int(time.time()), "message": "",
        })
        publish(pid_file, child.pid)
        time.sleep(0.7)
        if child.poll() is not None:
            emit(uid, session, "exit", child.returncode, "ERROR")
            raise RuntimeError("sstpc exited during startup; see connection log")
    except Exception:
        # Never leave a running tunnel behind if publishing its PID failed.
        if child is not None and child.poll() is None:
            try:
                os.killpg(child.pid, signal.SIGKILL)
            except ProcessLookupError:
                pass
            child.wait()
        pid_file.unlink(missing_ok=True)
        state_file.unlink(missing_ok=True)
        route_state.unlink(missing_ok=True)
        remove_secret(route_token)
        raise
    finally:
        os.close(fd)
    print("Connection started")


if __name__ == "__main__":
    try:
        main()
    except Exception as exc:
        print(str(exc), file=sys.stderr)
        sys.exit(1)

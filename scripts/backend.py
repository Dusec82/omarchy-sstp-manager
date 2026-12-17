#!/usr/bin/env python3
"""Unprivileged profile and status store for SSTP Manager."""
import fcntl
import hashlib
import secrets
import ipaddress
import json
import os
import re
import stat
import subprocess
import sys
import tempfile
from pathlib import Path
from vpn_events import RUNTIME, read_log, record

BASE = Path.home() / ".config/omarchy/sstp-manager"
PROFILES = BASE / "profiles"
LOG = RUNTIME / f"{os.getuid()}.log"
FAILURES = Path(f"/run/user/{os.getuid()}/sstp-manager-errors.log")
ID_RE = re.compile(r"^[a-zA-Z0-9_-]{1,48}$")
ALLOWED = {"name", "server", "port", "username", "password", "certWarn", "saveServerRoute", "proxy", "tlsVersion", "caCert", "routeMode", "routes", "dnsServers", "dnsDomains", "pppOptions", "debugLogging", "tlsExt"}


def ensure_dirs():
    PROFILES.mkdir(parents=True, exist_ok=True, mode=0o700)
    os.chmod(BASE, 0o700)
    os.chmod(PROFILES, 0o700)


def profile_path(profile_id):
    if not ID_RE.fullmatch(str(profile_id)):
        raise ValueError("Invalid profile id")
    return PROFILES / (profile_id + ".json")


def valid_profile(data):
    if not isinstance(data, dict):
        raise ValueError("Profile must be an object")
    data = {key: value for key, value in data.items() if key in ALLOWED}
    for key, limit in (("name", 80), ("server", 253), ("username", 256), ("password", 1024), ("proxy", 512), ("caCert", 1024)):
        value = str(data.get(key, ""))
        if len(value) > limit or "\x00" in value or "\n" in value:
            raise ValueError("Invalid " + key)
        data[key] = value
    if not data["name"].strip() or not data["server"].strip():
        raise ValueError("Profile name and server are required")
    if not re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9.:%_-]*", data["server"]):
        raise ValueError("Server must be a hostname or IP address")
    data["port"] = int(data.get("port", 443))
    if not 1 <= data["port"] <= 65535:
        raise ValueError("Port must be between 1 and 65535")
    if data.get("proxy") and not re.fullmatch(r"https?://[A-Za-z0-9._:-]+(?::[0-9]{1,5})?", data["proxy"]):
        raise ValueError("Proxy must be an http(s) URL without credentials or path")
    if data.get("tlsVersion", "default") not in ("default", "1.0", "1.1", "1.2", "1.3"):
        raise ValueError("Unsupported TLS version")
    if data.get("caCert") and (not data["caCert"].startswith("/") or ".." in Path(data["caCert"]).parts):
        raise ValueError("CA certificate path must be absolute")
    data["routeMode"] = data.get("routeMode", "split")
    if data["routeMode"] not in ("split", "full"):
        raise ValueError("Invalid route mode")
    routes = data.get("routes", [])
    if not isinstance(routes, list) or len(routes) > 32:
        raise ValueError("Split routes must be a list of at most 32 CIDR networks")
    clean_routes = []
    for route in routes:
        if not isinstance(route, str) or "/" not in route.strip():
            raise ValueError("Split routes must use CIDR notation, such as 192.168.1.0/24")
        try:
            network = ipaddress.ip_network(route.strip(), strict=False)
        except ValueError as error:
            raise ValueError("Invalid split route: " + str(route)) from error
        if network.prefixlen == 0:
            raise ValueError("A /0 route would replace the default route; use full-tunnel mode instead")
        clean_routes.append(str(network))
    data["routes"] = list(dict.fromkeys(clean_routes))
    if data["routeMode"] == "split" and not data["routes"]:
        raise ValueError("Add at least one work network for split tunneling, or enable full-tunnel mode")
    dns_servers = data.get("dnsServers", [])
    dns_domains = data.get("dnsDomains", [])
    if not isinstance(dns_servers, list) or len(dns_servers) > 8:
        raise ValueError("Corporate DNS servers must be a list of at most 8 IP addresses")
    clean_dns_servers = []
    for server in dns_servers:
        try:
            address = ipaddress.ip_address(str(server).strip())
        except ValueError as error:
            raise ValueError("Corporate DNS servers must be IPv4 or IPv6 addresses") from error
        clean_dns_servers.append(str(address))
    data["dnsServers"] = list(dict.fromkeys(clean_dns_servers))
    if not isinstance(dns_domains, list) or len(dns_domains) > 32:
        raise ValueError("DNS routing domains must be a list of at most 32 domains")
    clean_dns_domains = []
    for domain in dns_domains:
        if not isinstance(domain, str):
            raise ValueError("DNS routing domains must be domain names")
        normalized = domain.strip().lower().removeprefix("~").rstrip(".")
        if len(normalized) > 253 or not re.fullmatch(r"(?=.{1,253}$)(?:[a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?\.)+[a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?", normalized):
            raise ValueError("Invalid DNS routing domain: " + domain)
        clean_dns_domains.append(normalized)
    data["dnsDomains"] = list(dict.fromkeys(clean_dns_domains))
    if bool(data["dnsServers"]) != bool(data["dnsDomains"]):
        raise ValueError("Set both corporate DNS servers and DNS routing domains, or leave both empty")
    allowed_ppp = {"require-mschap-v2", "refuse-eap", "usepeerdns", "defaultroute", "nodefaultroute", "noauth", "noipdefault", "noccp", "mtu"}
    opts = data.get("pppOptions", [])
    if not isinstance(opts, list):
        opts = []
    clean = []
    for opt in opts:
        if isinstance(opt, str) and (opt in allowed_ppp or (re.fullmatch(r"mtu=(?:[0-9]{3,4})", opt) and 576 <= int(opt.split("=", 1)[1]) <= 1500)):
            clean.append(opt)
    data["pppOptions"] = list(dict.fromkeys(clean))
    data["certWarn"] = bool(data.get("certWarn", False))
    data["saveServerRoute"] = bool(data.get("saveServerRoute", True))
    data["debugLogging"] = data.get("debugLogging") is True
    data["tlsExt"] = data.get("tlsExt") is True
    data["tlsVersion"] = data.get("tlsVersion", "default")
    return data


def write_json(path, value):
    fd, tmp = tempfile.mkstemp(dir=path.parent, prefix=".profile-")
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as stream:
            os.fchmod(fd, 0o600)
            json.dump(value, stream, ensure_ascii=False, indent=2)
            stream.flush()
            os.fsync(stream.fileno())
        os.replace(tmp, path)
    finally:
        Path(tmp).unlink(missing_ok=True)


def profile_bytes(path):
    fd = os.open(path, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK | os.O_NOCTTY)
    with os.fdopen(fd, "rb") as stream:
        st = os.fstat(fd)
        if not stat.S_ISREG(st.st_mode) or st.st_uid != os.getuid() or st.st_mode & 0o077:
            raise ValueError("Expected a private regular profile owned by the current user")
        raw = stream.read(65537)
        if len(raw) > 65536:
            raise ValueError("Profile is too large")
        return raw


def read_profile(path):
    return json.loads(profile_bytes(path))


HELPER = Path("/usr/lib/omarchy-sstp-manager/privileged.py")


def require_secret_helper():
    if not HELPER.is_file() or b"def read_vpn_secret(" not in HELPER.read_bytes():
        raise RuntimeError("Update the SSTP helper first: sudo ./scripts/install.sh")


def keyring(action, ident, ref, password=None):
    if not isinstance(ref, str) or not re.fullmatch(r"[a-f0-9]{32}", ref):
        raise ValueError("Invalid Secret Service reference")
    args = ["/usr/bin/secret-tool", action]
    if action == "store":
        args += ["--label=SSTP Manager - " + ident]
    args += ["application", "org.dusec.sstp-manager", "profile", ident, "entry", ref]
    try:
        result = subprocess.run(args, input=(password or "").encode(), capture_output=True, timeout=45)
    except (OSError, subprocess.TimeoutExpired):
        raise RuntimeError("Secret Service unavailable. Install libsecret and unlock your keyring.") from None
    if result.returncode:
        raise RuntimeError("Secret Service operation failed. Unlock your keyring or check the saved VPN password.")
    if action == "lookup":
        return result.stdout.decode("utf-8")


def validate_password(password):
    if not isinstance(password, str) or not password or len(password) > 1024 or any(c in password for c in "\x00\r\n"):
        raise ValueError("Invalid or missing VPN password")
    return password


def save_profile(path, data, previous):
    require_secret_helper()
    old_ref = previous.get("secretId")
    password = data.pop("password", "") or previous.get("password", "")
    if not password and old_ref:
        data["secretId"] = old_ref
        write_json(path, data)
        return
    validate_password(password)
    # Stage a separate entry so a failed update cannot overwrite the old secret.
    ref = secrets.token_hex(16)
    keyring("store", path.stem, ref, password)
    try:
        if keyring("lookup", path.stem, ref) != password:
            raise RuntimeError("Secret Service verification failed. Profile unchanged.")
        data["secretId"] = ref
        write_json(path, data)
    except Exception:
        try:
            keyring("clear", path.stem, ref)
        except RuntimeError:
            pass
        raise
    if old_ref:
        try:
            keyring("clear", path.stem, old_ref)
        except RuntimeError:
            raise RuntimeError("Profile saved, but the previous keyring entry could not be removed.") from None


def migrate(path):
    item = read_profile(path)
    if not item.get("password"):
        return False
    save_profile(path, dict(item), item)
    return True


def credential_input(path):
    require_secret_helper()
    migrate(path)
    raw = profile_bytes(path)
    item = json.loads(raw)
    password = validate_password(keyring("lookup", path.stem, item.get("secretId")))
    # Bind the input to the exact snapshot read by the privileged process.
    return json.dumps([hashlib.sha256(raw).hexdigest(), password]) + "\n"


def route_lookup(address):
    network = ipaddress.ip_address(address)
    family = "-6" if network.version == 6 else "-4"
    result = subprocess.run(
        ["/usr/bin/ip", "-j", family, "route", "get", str(network)],
        text=True,
        capture_output=True,
        timeout=3,
        check=False,
    )
    if result.returncode != 0:
        return {"interface": "", "error": (result.stderr or result.stdout).strip()[:240]}
    try:
        rows = json.loads(result.stdout)
        row = rows[0] if rows else {}
        return {"interface": str(row.get("dev", "")), "gateway": str(row.get("gateway", ""))}
    except (ValueError, TypeError, IndexError):
        return {"interface": "", "error": "Could not parse ip route output"}


QUICK = Path("/usr/lib/omarchy-sstp-manager/quick.py")
GRANTS = Path("/var/lib/omarchy-sstp-manager/approvals")


def approved(path):
    try:
        grant = GRANTS / ("%d-%s.v2" % (os.getuid(), path.stem))
        return QUICK.is_file() and grant.stat().st_mtime_ns == path.stat().st_ctime_ns
    except OSError:
        return False


def clear_log(path):
    try:
        fd = os.open(path, os.O_WRONLY | os.O_NOFOLLOW | os.O_NONBLOCK)
    except FileNotFoundError:
        return
    try:
        metadata = os.fstat(fd)
        if metadata.st_uid != os.getuid() or not stat.S_ISREG(metadata.st_mode):
            raise PermissionError("Invalid VPN log")
        os.ftruncate(fd, 0)
    finally:
        os.close(fd)


def log_failure(error):
    # Early failures may precede the creation of the root-managed runtime directory.
    if len(sys.argv) < 3 or sys.argv[1] not in ("connect", "disconnect", "test", "retry"):
        return
    key = "operationFailed"
    if "Secret Service" in str(error):
        key = "keyring"
    elif "Approve passwordless" in str(error):
        key = "reapprove"
    elif isinstance(error, subprocess.TimeoutExpired):
        key = "timeout"
    elif "sstpc exited during startup" in str(error):
        return  # The helper already recorded the exact exit code.
    try:
        fd = os.open(FAILURES, os.O_APPEND | os.O_CREAT | os.O_WRONLY | os.O_NOFOLLOW | os.O_NONBLOCK, 0o600)
        try:
            if os.fstat(fd).st_size > 262144:
                os.ftruncate(fd, 0)
            ident = sys.argv[2] if ID_RE.fullmatch(sys.argv[2]) else ""
            record(fd, secrets.token_hex(6), key, ident, "ERROR")
        finally:
            os.close(fd)
    except OSError:
        pass


def active_session():
    # An atomic file replacement can still occur between reading two files.
    state = RUNTIME / f"{os.getuid()}.json"
    pid_file = RUNTIME / f"{os.getuid()}.pid"
    for _ in range(2):
        pid = int(pid_file.read_text().strip())
        value = json.loads(state.read_text(encoding="utf-8"))
        if value.get("pid", pid) == pid and value.get("state") != "disconnected":
            try:
                os.kill(pid, 0)
            except PermissionError:
                pass
            return value
    raise ProcessLookupError("VPN session changed")


BUNDLE_VERSION = "org.dusec.sstp-manager/profiles/1"
BUNDLE_LIMIT = 8 * 1024 * 1024
PORTABLE = ALLOWED - {"password"}


def portable_profile(item):
    if not isinstance(item, dict) or set(item) - PORTABLE:
        raise ValueError("Invalid profile fields")
    for key, value in item.items():
        if key in ("routes", "dnsServers", "dnsDomains", "pppOptions"):
            if not isinstance(value, list) or not all(isinstance(v, str) for v in value):
                raise ValueError("Invalid profile list")
        elif key in ("certWarn", "saveServerRoute", "debugLogging", "tlsExt"):
            if not isinstance(value, bool):
                raise ValueError("Invalid profile switch")
        elif key == "port":
            if value != 443:
                raise ValueError("Unsupported port")
        elif not isinstance(value, str) or any(ord(c) < 32 for c in value):
            raise ValueError("Invalid profile text")
    clean = valid_profile(item)
    clean.pop("password", None)
    if not clean["username"].strip() or clean["pppOptions"] != item.get("pppOptions", []):
        raise ValueError("Invalid username or PPP options")
    if len(json.dumps(clean, ensure_ascii=False, indent=2).encode()) > 65536:
        raise ValueError("Profile is too large")
    return clean


def transfer_profiles(command, filename):
    path = Path(filename).expanduser()
    if not path.is_absolute() or path.suffix.lower() != ".json" or path.resolve().is_relative_to(PROFILES.resolve()):
        raise ValueError("transferPath")
    if command == "export":
        items = []
        for source in sorted(PROFILES.glob("*.json")):
            item = read_profile(source)
            items.append(portable_profile({k: v for k, v in item.items() if k in PORTABLE}))
        if not items:
            raise ValueError("emptyProfiles")
        payload = json.dumps({"format": BUNDLE_VERSION, "profiles": items}, ensure_ascii=False, indent=2).encode()
        if len(payload) > BUNDLE_LIMIT:
            raise ValueError("transferSize")
        # Never overwrite an existing backup or follow a destination link.
        fd = os.open(path, os.O_CREAT | os.O_EXCL | os.O_WRONLY | os.O_NOFOLLOW, 0o600)
        try:
            with os.fdopen(fd, "wb") as stream:
                stream.write(payload)
                stream.flush()
                os.fsync(stream.fileno())
        except Exception:
            path.unlink(missing_ok=True)
            raise
        return {"count": len(items), "path": str(path)}

    fd = os.open(path, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK | os.O_NOCTTY)
    with os.fdopen(fd, "rb") as stream:
        if not stat.S_ISREG(os.fstat(fd).st_mode):
            raise ValueError("transferPath")
        raw = stream.read(BUNDLE_LIMIT + 1)
    if len(raw) > BUNDLE_LIMIT:
        raise ValueError("transferSize")
    bundle = json.loads(raw)
    if (not isinstance(bundle, dict) or bundle.get("format") != BUNDLE_VERSION
            or not isinstance(bundle.get("profiles"), list) or not bundle["profiles"]):
        raise ValueError("invalidBundle")
    # Validate the whole bundle before writing any file. Imported profiles get
    # fresh IDs and cannot inherit any Secret Service or Polkit authorization.
    items = [portable_profile(item) for item in bundle["profiles"]]
    existing = set()
    for source in PROFILES.glob("*.json"):
        item = read_profile(source)
        existing.add((item.get("name"), item.get("server"), item.get("username")))
    created = []
    try:
        for item in items:
            key = item["name"], item["server"], item["username"]
            if key in existing:
                continue
            target = profile_path("p" + secrets.token_hex(16))
            if target.exists():
                raise FileExistsError
            write_json(target, item)
            created.append(target)
            existing.add(key)
    except Exception:
        for target in created:
            target.unlink(missing_ok=True)
        raise
    return {"count": len(created), "skipped": len(items) - len(created)}


def retry_preference(path):
    # Store this independently: editing the approved profile would revoke it.
    return BASE / "reconnect" / path.name


def retry_enabled(path):
    try:
        return approved(path) and read_profile(retry_preference(path)) == {"revision": path.stat().st_ctime_ns}
    except (OSError, ValueError):
        return False


def set_retry(path, enabled):
    pref = retry_preference(path)
    if enabled:
        if not approved(path) or not read_profile(path).get("secretId"):
            raise ValueError("retryApproval")
        pref.parent.mkdir(mode=0o700, exist_ok=True)
        write_json(pref, {"revision": path.stat().st_ctime_ns})
    else:
        pref.unlink(missing_ok=True)


def last_session():
    try:
        return json.loads((RUNTIME / f"{os.getuid()}.json").read_text())
    except FileNotFoundError:
        return {}


def can_retry(path):
    if not retry_enabled(path):
        return False
    current = last_session()
    if current and (current.get("state") == "disconnected" or current.get("profileId") != path.stem):
        return False
    try:
        active_session()
    except (FileNotFoundError, ProcessLookupError):
        return True
    return False


def run():
    command = sys.argv[1] if len(sys.argv) > 1 else "list"
    if command not in ("logs", "clear-logs"):
        ensure_dirs()
    if command in ("save", "duplicate", "delete", "migrate", "connect", "disconnect", "test", "approve", "revoke", "retry", "set-retry", "import", "export"):
        with (BASE / ".profiles.lock").open("a") as lock:
            fcntl.flock(lock, fcntl.LOCK_EX)
            return dispatch(command)
    return dispatch(command)


def dispatch(command):
    if command in ("import", "export"):
        try:
            result = transfer_profiles(command, sys.argv[2])
        except FileExistsError:
            raise ValueError("transferExists") from None
        except OSError:
            raise ValueError("transferPath") from None
        except (ValueError, TypeError, RecursionError) as error:
            if str(error) in ("transferPath", "transferSize", "emptyProfiles"):
                raise
            raise ValueError("invalidBundle") from None
        print(json.dumps(result))
    elif command == "set-retry":
        set_retry(profile_path(sys.argv[2]), sys.argv[3] == "on")
        print(json.dumps({"ok": True}))
    elif command == "migrate":
        count = sum(migrate(profile_path(p.stem)) for p in PROFILES.glob("*.json"))
        print(json.dumps({"migrated": count}))
    elif command == "list":
        rows = []
        for path in sorted(PROFILES.glob("*.json")):
            try:
                item = read_profile(path)
                item["id"] = path.stem
                item["hasPassword"] = bool(item.pop("password", "") or item.get("secretId"))
                item.pop("secretId", None)
                item["quick"] = approved(path)
                item["autoReconnect"] = retry_enabled(path)
                item["quickAvailable"] = QUICK.is_file()
                rows.append(item)
            except Exception:
                continue
        print(json.dumps(rows))
    elif command == "save":
        payload = json.loads(sys.stdin.readline())
        if not isinstance(payload, dict):
            raise ValueError("Invalid profile payload")
        ident = str(payload.get("id", ""))
        data = valid_profile(payload.get("profile", {}))
        target = profile_path(ident)
        previous = read_profile(target) if target.exists() else {}
        save_profile(target, data, previous)
        print(json.dumps({"ok": True}))
    elif command == "delete":
        path = profile_path(sys.argv[2])
        if path.exists():
            ref = read_profile(path).get("secretId")
            if ref:
                keyring("clear", path.stem, ref)
            path.unlink()
            set_retry(path, False)
        print(json.dumps({"ok": True}))
    elif command == "duplicate":
        original = profile_path(sys.argv[2])
        target = profile_path(sys.argv[3])
        if target.exists():
            raise ValueError("Profile already exists")
        source = read_profile(original)
        if source.get("secretId"):
            source["password"] = keyring("lookup", original.stem, source["secretId"])
        source["name"] = str(source.get("name", "Profile"))[:75] + " copy"
        if source.get("password"):
            save_profile(target, valid_profile(source), {})
        else:
            write_json(target, portable_profile({k: v for k, v in source.items() if k in PORTABLE}))
        print(json.dumps({"ok": True}))
    elif command == "status":
        try:
            value = active_session()
            interface = str(value.get("pppInterface", ""))
            if re.fullmatch(r"ppp[0-9]+", interface):
                try:
                    links = json.loads(subprocess.check_output(["/usr/bin/ip", "-j", "address", "show", "dev", interface], text=True, timeout=2))
                    for link in links:
                        if link.get("ifname") != interface:
                            continue
                        for addr in link.get("addr_info", []):
                            if addr.get("family") == "inet":
                                value["ip"] = addr.get("local", "")
                                value["state"] = "connected"
                                stats = Path("/sys/class/net") / interface / "statistics"
                                for direction in ("rx", "tx"):
                                    try:
                                        value[direction + "Bytes"] = int((stats / (direction + "_bytes")).read_text())
                                    except (OSError, ValueError):
                                        # The interface can disappear during disconnect.
                                        pass
                                break
                except Exception:
                    pass
            dns = []
            for resolver in (Path("/etc/ppp/resolv.conf"), Path("/run/pppd/resolv.conf")):
                try:
                    for line in resolver.read_text(encoding="utf-8", errors="replace").splitlines():
                        fields = line.split()
                        if len(fields) == 2 and fields[0] == "nameserver" and fields[1] not in dns:
                            dns.append(fields[1])
                except OSError:
                    continue
            value["dns"] = value.get("dnsServers") or dns
            value["autoReconnect"] = retry_enabled(profile_path(value["profileId"]))
            value.setdefault("dnsDomains", [])
            value.setdefault("dnsErrors", [])
            print(json.dumps(value))
        except (FileNotFoundError, ProcessLookupError):
            last = last_session()
            print(json.dumps({"state": "disconnected", "profileId": "", "ip": "", "since": 0, "message": "",
                              "manual": last.get("state") == "disconnected"}))
    elif command == "diagnostics":
        try:
            value = active_session()
        except (FileNotFoundError, ProcessLookupError, ValueError):
            raise RuntimeError("SSTP is not connected; connect a profile before checking routes")
        interface = str(value.get("pppInterface", ""))
        if not re.fullmatch(r"ppp[0-9]+", interface):
            raise RuntimeError("Waiting for the SSTP PPP interface; try route check again in a moment")
        checks = []
        for route in value.get("splitRoutes", []):
            network = ipaddress.ip_network(route, strict=False)
            offset = 2 if network.num_addresses > 3 else 1 if network.num_addresses > 2 else 0
            probe = network.network_address + offset
            actual = route_lookup(probe)
            checks.append({
                "network": str(network),
                "probe": str(probe),
                "interface": actual.get("interface", ""),
                "ok": actual.get("interface", "") == interface,
                "installed": str(network) in value.get("installedRoutes", []),
                "error": actual.get("error", ""),
            })
        internet = route_lookup("1.1.1.1")
        internet_interface = internet.get("interface", "")
        internet_expected_on_vpn = value.get("routeMode") == "full"
        value = {
            "profileName": str(value.get("profileName", "SSTP")),
            "routeMode": str(value.get("routeMode", "split")),
            "pppInterface": interface,
            "routes": checks,
            "routeErrors": value.get("routeErrors", []),
            "internetInterface": internet_interface,
            "internetExpectedOnVpn": internet_expected_on_vpn,
            "internetOk": bool(internet_interface) and ((internet_interface == interface) == internet_expected_on_vpn),
            "internetRouteError": internet.get("error", ""),
        }
        print(json.dumps(value))
    elif command == "logs":
        rows = read_log(LOG) + read_log(FAILURES)
        print(json.dumps(sorted(rows, key=lambda row: row["time"])[-300:]))
    elif command == "clear-logs":
        for log_path in (LOG, FAILURES):
            clear_log(log_path)
        print(json.dumps({"ok": True}))
    elif command in ("connect", "disconnect", "test", "approve", "revoke", "retry"):
        ident = sys.argv[2] if len(sys.argv) > 2 else ""
        path = profile_path(ident)
        automatic = command == "retry"
        if automatic and not can_retry(path):
            sys.exit(3)
        if automatic:
            command = "connect"
        try:
            payload = credential_input(path) if command in ("connect", "test", "approve") else ""
        except (ValueError, RuntimeError) as error:
            if not automatic:
                raise
            log_failure(error)
            sys.exit(4)
        if automatic and not can_retry(path):
            sys.exit(3)
        helper = str(HELPER)
        if automatic or command == "revoke" or (command in ("connect", "disconnect") and approved(path)):
            helper = str(QUICK)
        if command in ("approve", "revoke") and not QUICK.is_file():
            raise RuntimeError("Run sudo ./scripts/install.sh from the updated plugin directory first")
        result = subprocess.run(["/usr/bin/pkexec", "--disable-internal-agent", helper, command, ident], input=payload, text=True, capture_output=True, timeout=45)
        if command == "revoke" and not result.returncode:
            set_retry(path, False)
        if result.stdout:
            print(result.stdout.strip())
        if result.returncode:
            if automatic and (result.returncode in (126, 127) or "Approve passwordless" in result.stderr):
                log_failure(RuntimeError("Approve passwordless access again"))
                sys.exit(3)
            raise RuntimeError(result.stderr.strip() or "Privileged helper failed")
    else:
        raise ValueError("Unknown command")


if __name__ == "__main__":
    try:
        run()
    except Exception as error:
        log_failure(error)
        print(json.dumps({"error": str(error)}), file=sys.stderr)
        sys.exit(1)

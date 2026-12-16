#!/usr/bin/env python3
"""Install and remove profile-approved split routes from PPP lifecycle hooks."""
import ipaddress
import json
import os
import re
import subprocess
import sys
import syslog
from pathlib import Path
from vpn_session import publish, session_lock
from vpn_events import emit
from chap_secrets import remove_secret

STATE_DIR = Path("/run/omarchy-sstp-manager/routes")
RUNTIME_DIR = STATE_DIR.parent
TOKEN_RE = re.compile(r"^sstpm-([0-9]+)-([A-Za-z0-9_-]{1,48})-([a-f0-9]{24})$")
IFACE_RE = re.compile(r"^ppp[0-9]+$")


def log(priority, message):
    syslog.syslog(priority, message)


def atomic_write(path, value):
    temporary = path.with_suffix(".tmp")
    fd = os.open(temporary, os.O_WRONLY | os.O_CREAT | os.O_TRUNC | getattr(os, "O_NOFOLLOW", 0), 0o600)
    with os.fdopen(fd, "w", encoding="utf-8") as stream:
        json.dump(value, stream)
        stream.flush()
        os.fsync(stream.fileno())
    os.replace(temporary, path)
    os.chmod(path, 0o600)


def read_state(path):
    fd = os.open(path, os.O_RDONLY | getattr(os, "O_NOFOLLOW", 0))
    info = os.fstat(fd)
    if info.st_uid != 0 or info.st_mode & 0o077:
        os.close(fd)
        raise RuntimeError("unsafe route state permissions")
    with os.fdopen(fd, "r", encoding="utf-8") as stream:
        value = json.load(stream)
    routes = value.get("routes", [])
    if not isinstance(routes, list) or len(routes) > 32:
        raise RuntimeError("invalid route state")
    normalized = []
    for route in routes:
        if not isinstance(route, str) or "/" not in route.strip():
            raise RuntimeError("split routes must use CIDR notation")
        network = ipaddress.ip_network(route.strip(), strict=False)
        if network.prefixlen == 0:
            raise RuntimeError("default routes are not accepted by split-route hooks")
        normalized.append(str(network))
    value["routes"] = list(dict.fromkeys(normalized))
    servers = value.get("dnsServers", [])
    domains = value.get("dnsDomains", [])
    if not isinstance(servers, list) or len(servers) > 8 or not isinstance(domains, list) or len(domains) > 32:
        raise RuntimeError("invalid DNS route state")
    value["dnsServers"] = list(dict.fromkeys(str(ipaddress.ip_address(server)) for server in servers))
    clean_domains = []
    for domain in domains:
        normalized_domain = str(domain).strip().lower().removeprefix("~").rstrip(".")
        if not re.fullmatch(r"(?=.{1,253}$)(?:[a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?\.)+[a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?", normalized_domain):
            raise RuntimeError("invalid DNS routing domain")
        clean_domains.append(normalized_domain)
    value["dnsDomains"] = list(dict.fromkeys(clean_domains))
    if bool(value["dnsServers"]) != bool(value["dnsDomains"]):
        raise RuntimeError("DNS servers and routing domains must be configured together")
    return value


def read_runtime(uid):
    path = RUNTIME_DIR / f"{uid}.json"
    try:
        fd = os.open(path, os.O_RDONLY | os.O_NOFOLLOW)
    except FileNotFoundError:
        return {}
    with os.fdopen(fd, "r", encoding="utf-8") as stream:
        info = os.fstat(fd)
        if info.st_uid != 0 or info.st_mode & 0o022:
            raise RuntimeError("unsafe runtime status permissions")
        return json.load(stream)


def route_command(action, network, interface):
    parsed = ipaddress.ip_network(network, strict=False)
    family = "-6" if parsed.version == 6 else "-4"
    return subprocess.run(
        ["/usr/bin/ip", family, "route", action, str(parsed), "dev", interface],
        text=True,
        capture_output=True,
        timeout=5,
        check=False,
    )


def resolver_command(*arguments):
    command = ["/usr/bin/resolvectl", *arguments]
    try:
        return subprocess.run(
            command,
            text=True,
            capture_output=True,
            timeout=5,
            check=False,
        )
    except subprocess.TimeoutExpired:
        return subprocess.CompletedProcess(command, 124, "", "resolvectl timed out")
    except OSError as error:
        return subprocess.CompletedProcess(command, 127, "", str(error))


def resolver_error(result, fallback):
    return (result.stderr or result.stdout).strip()[:240] or fallback


def rollback_dns(interface):
    result = resolver_command("revert", interface)
    if result.returncode == 0:
        return ""
    detail = resolver_error(result, "resolvectl revert failed")
    log(syslog.LOG_ERR, "could not roll back DNS on %s: %s" % (interface, detail))
    return "DNS rollback: " + detail


def apply_dns(state, interface):
    errors = []
    if not state["dnsServers"]:
        return errors

    # Install the routing scope first so adding DNS servers cannot temporarily
    # make them eligible for unrelated queries on this link.
    route_domains = ["~" + domain for domain in state["dnsDomains"]]
    result = resolver_command("domain", interface, *route_domains)
    if result.returncode:
        errors.append("DNS routing domains: " + resolver_error(result, "resolvectl failed"))
        rollback_error = rollback_dns(interface)
        if rollback_error:
            errors.append(rollback_error)
        for error in errors:
            log(syslog.LOG_ERR, "could not configure DNS on %s: %s" % (interface, error))
        return errors

    result = resolver_command("dns", interface, *state["dnsServers"])
    if result.returncode:
        errors.append("DNS servers: " + resolver_error(result, "resolvectl failed"))
        rollback_error = rollback_dns(interface)
        if rollback_error:
            errors.append(rollback_error)
    for error in errors:
        log(syslog.LOG_ERR, "could not configure DNS on %s: %s" % (interface, error))
    return errors


def revert_dns(state, interface):
    if not state["dnsServers"]:
        return []
    result = resolver_command("revert", interface)
    if result.returncode:
        error = "DNS cleanup: " + resolver_error(result, "resolvectl failed")
        log(syslog.LOG_WARNING, "could not revert DNS on %s: %s" % (interface, error))
        return [error]
    return []


def main():
    syslog.openlog("sstp-manager-routes", syslog.LOG_PID, syslog.LOG_DAEMON)
    # pppd passes: interface, tty, speed, local IP, remote IP, ipparam.
    if os.geteuid() != 0 or len(sys.argv) != 8:
        return 0
    mode = sys.argv[1]
    interface = sys.argv[2]
    token = sys.argv[7]
    match = TOKEN_RE.fullmatch(token)
    if mode not in ("up", "down") or not match or not IFACE_RE.fullmatch(interface):
        return 0

    uid, profile_id = int(match.group(1)), match.group(2)
    with session_lock(RUNTIME_DIR, uid):
        return handle_locked(uid, profile_id, mode, interface, token)


def handle_locked(uid, profile_id, mode, interface, token):
    state_path = STATE_DIR / (token + ".json")
    try:
        state = read_state(state_path)
    except FileNotFoundError:
        return 0
    if state.get("uid") != uid or state.get("profileId") != profile_id:
        raise RuntimeError("route authorization does not match ipparam")
    session = state.get("session", "")
    runtime = read_runtime(uid)
    # A late hook must not modify a new connection, even for the same profile.
    if not session or session != runtime.get("session"):
        if mode == "down":
            remove_secret(token)
            state_path.unlink(missing_ok=True)
        return 0
    if mode == "up":
        if runtime.get("profileId") != profile_id or runtime.get("state") == "disconnected":
            return 0
        emit(uid, session, "linkUp", interface, "OK")
        try:
            emit(uid, session, "address", ipaddress.ip_address(sys.argv[5]), "OK")
        except ValueError:
            pass
        state["interface"] = interface
        state["installed"] = []
        state["errors"] = []
        atomic_write(state_path, state)
        for network in state["routes"]:
            result = route_command("add", network, interface)
            if result.returncode == 0:
                state["installed"].append(network)
                atomic_write(state_path, state)
                emit(uid, session, "routeAdded", network, "OK")
                log(syslog.LOG_INFO, "added %s dev %s" % (network, interface))
            else:
                detail = (result.stderr or result.stdout).strip()[:240]
                state["errors"].append("%s: %s" % (network, detail))
                atomic_write(state_path, state)
                emit(uid, session, "routeFail", network, "ERROR")
                log(syslog.LOG_ERR, "could not add %s dev %s: %s" % (network, interface, detail))
        dns_errors = apply_dns(state, interface)
        if state["dnsServers"]:
            if dns_errors:
                emit(uid, session, "dnsDomainFail" if dns_errors[0].startswith("DNS routing") else "dnsFail", interface, "ERROR")
            else:
                emit(uid, session, "dnsOk", interface, "OK")
                emit(uid, session, "dnsCounts", len(state["dnsDomains"]), "INFO", True)
        runtime.update({
            "pppInterface": interface,
            "routeMode": state.get("routeMode", "split"),
            "splitRoutes": state["routes"],
            "installedRoutes": state["installed"],
            "routeErrors": state["errors"],
            "dnsServers": state["dnsServers"],
            "dnsDomains": state["dnsDomains"],
            "dnsErrors": dns_errors,
        })
        publish(RUNTIME_DIR / f"{uid}.json", runtime)
        if state["errors"] or dns_errors:
            emit(uid, session, "partial", "", "WARN")
        else:
            emit(uid, session, "connected", "", "OK")
        return 0

    state_interface = state.get("interface", "")
    if state_interface and state_interface != interface:
        raise RuntimeError("ip-down interface does not match route state")
    for network in state.get("installed", []):
        result = route_command("del", network, interface)
        if result.returncode == 0:
            emit(uid, session, "routeRemoved", network, "OK", True)
            log(syslog.LOG_INFO, "removed %s dev %s" % (network, interface))
        else:
            detail = (result.stderr or result.stdout).strip()[:240]
            if not (Path("/sys/class/net") / interface).exists():
                emit(uid, session, "linkGone", interface, "INFO", True)
                continue
            emit(uid, session, "removeFail", network, "WARN")
            log(syslog.LOG_WARNING, "could not remove %s dev %s: %s" % (network, interface, detail))
    dns_errors = revert_dns(state, interface)
    if dns_errors:
        emit(uid, session, "dnsCleanup", interface, "WARN")
    runtime.update({"pppInterface": "", "installedRoutes": [], "dnsErrors": dns_errors})
    publish(RUNTIME_DIR / f"{uid}.json", runtime)
    remove_secret(token)
    state_path.unlink(missing_ok=True)
    emit(uid, session, "linkDown", interface, "INFO")
    return 0


if __name__ == "__main__":
    try:
        raise SystemExit(main())
    except Exception as error:
        syslog.openlog("sstp-manager-routes", syslog.LOG_PID, syslog.LOG_DAEMON)
        log(syslog.LOG_ERR, str(error))
        raise SystemExit(1)

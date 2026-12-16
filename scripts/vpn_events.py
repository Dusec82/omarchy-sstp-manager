"""Private JSON lines. Never persist free-form output from the VPN clients."""
import json
import os
from pathlib import Path
import re
import stat
import sys
import time

RUNTIME = Path("/run/omarchy-sstp-manager")


def record(fd, session, event, value="", level="INFO", detail=False):
    row = dict(time=time.time(), session=session, event=event, value=str(value)[:100],
               level=level, detail=detail)
    try:
        os.write(fd, (json.dumps(row) + "\n").encode())
    except OSError:
        pass  # Diagnostics must not interrupt a connection or PPP cleanup.


def open_log(uid):
    path = RUNTIME / f"{uid}.log"
    fd = os.open(path, os.O_APPEND | os.O_WRONLY | os.O_CREAT | os.O_NOFOLLOW | os.O_NONBLOCK, 0o600)
    try:
        info = os.fstat(fd)
        if not stat.S_ISREG(info.st_mode) or info.st_nlink != 1 or info.st_uid not in (0, uid):
            raise PermissionError("Invalid VPN log")
        os.fchown(fd, uid, -1)
        os.fchmod(fd, 0o600)
        if info.st_size > 1024 * 1024:
            os.ftruncate(fd, 0)
        return fd
    except Exception:
        os.close(fd)
        raise


def emit(uid, session, *args):
    try:
        fd = open_log(uid)
    except OSError:
        return
    try:
        record(fd, session, *args)
    finally:
        os.close(fd)


# Only fixed classifications leave the pipe. Even debug packets can contain secrets.
PATTERNS = [
    ("authentication failed|authentication rejected", "authFailed", "ERROR"),
    ("certificate.*(failed|invalid|expired|mismatch|not trusted)", "certFailed", "ERROR"),
    ("could not resolve|failed to resolve", "resolveFailed", "ERROR"),
    ("handshake.*failed|could not perform http handshake", "handshakeFailed", "ERROR"),
    ("timed out|timeout waiting", "timeout", "ERROR"),
    ("connection failed|could not connect|connection refused", "unreachable", "ERROR"),
    ("connection was aborted|connection reset by peer", "aborted", "ERROR"),
    ("authentication succeeded|authentication successful", "authOk", "OK"),
    ("started ppp link negotiation", "pppStart", "INFO"),
    ("connection established", "sstpUp", "OK"),
    ("resolved .* to ", "resolvedHost", "OK"),
    ("connected to ", "tcpUp", "OK"),
    ("sending connect-request", "sstpRequest", "INFO"),
    ("terminating on terminated|sending disconnect", "stopping", "INFO"),
    ("lcp: timeout", "lcpTimeout", "ERROR"),
    ("peer refused to authenticate", "authFailed", "ERROR"),
    ("modem hangup|connection terminated", "pppEnd", "INFO"),
    ("sent \\[lcp |rcvd \\[lcp ", "lcp", "INFO"),
    ("sent \\[ipcp |rcvd \\[ipcp ", "ipcp", "INFO"),
]


def filter_stream(stream, fd, session):
    seen = set()
    for chunk in iter(lambda: stream.readline(4096), b""):
        for line in chunk.lower().decode("ascii", "ignore").split("\x00"):
            for pattern, event, level in PATTERNS:
                if re.search(pattern, line):
                    if event not in seen:
                        record(fd, session, event, "", level, level != "ERROR")
                        seen.add(event)
                    break


def read_log(path):
    try:
        with path.open("rb") as stream:
            stream.seek(max(0, os.fstat(stream.fileno()).st_size - 131072))
            lines = stream.read(131072).splitlines()
    except FileNotFoundError:
        return []
    rows = []
    for line in lines[-300:]:
        try:
            row = json.loads(line)
            if (isinstance(row, dict) and isinstance(row.get("time"), (float, int))
                    and row.get("level") in ("INFO", "OK", "WARN", "ERROR")
                    and all(isinstance(row.get(k), str) for k in ("event", "session", "value"))):
                rows.append(row)
        except (ValueError, RecursionError):
            continue
    return rows


if __name__ == "__main__":
    filter_stream(sys.stdin.buffer, 1, sys.argv[1])

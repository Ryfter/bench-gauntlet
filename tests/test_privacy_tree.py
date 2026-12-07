"""Tracked-tree privacy guard.

Personal hosts and non-documentation addresses must be unable to land in git.
The failure names the fix: use a ``box-a`` / ``box-b`` placeholder, or an RFC 5737
TEST-NET address (203.0.113.0/24, 198.51.100.0/24, 192.0.2.0/24).
"""
from __future__ import annotations

import re
import subprocess
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]

# Split so this file does not itself contain the scrubbed names.
_PERSONAL_HOST = re.compile(
    "|".join(("wra" + "ith", "fire" + "fly")),
    re.IGNORECASE,
)
_IPV4 = re.compile(r"\b(\d{1,3}(?:\.\d{1,3}){3})\b")
_URL = re.compile(r"https?://([^/\s)\]>\"'`]+)", re.IGNORECASE)
_TESTNET_PREFIXES = ("203.0.113.", "198.51.100.", "192.0.2.")
# The remediation note records the CGNAT range that was removed. The range, not a host.
_DOCUMENTED_CIDRS = ("100.64.0.0/10",)
_PLACEHOLDER_HOSTS = {"localhost", "127.0.0.1", "github.com", "laptop-hostname", "box"}


def _tracked() -> list[str]:
    out = subprocess.check_output(["git", "ls-files"], cwd=ROOT, text=True)
    return [line for line in out.splitlines() if line]


def _allowed_ip(ip: str, line: str) -> bool:
    if ip == "127.0.0.1" or ip.startswith(_TESTNET_PREFIXES):
        return True
    return any(ip in cidr and cidr in line for cidr in _DOCUMENTED_CIDRS)


def _allowed_host(host: str) -> bool:
    hostname = host.strip("[]").split(":")[0]
    if hostname.startswith("<") or hostname in _PLACEHOLDER_HOSTS:
        return True
    if hostname.startswith(("box-a", "box-b")):
        return True
    if len(hostname) == 1 and hostname.isalpha():
        return True
    return bool(_IPV4.fullmatch(hostname) and _allowed_ip(hostname, hostname))


def test_tracked_tree_has_no_personal_hosts_or_lan_addresses():
    problems: list[str] = []
    for rel in _tracked():
        if _PERSONAL_HOST.search(rel):
            problems.append(
                f"{rel}: personal hostname in path — rename it to a box-a/box-b placeholder"
            )
        path = ROOT / rel
        if not path.is_file():
            continue
        try:
            text = path.read_text(encoding="utf-8")
        except UnicodeDecodeError:
            continue
        for lineno, line in enumerate(text.splitlines(), 1):
            if _PERSONAL_HOST.search(line):
                problems.append(
                    f"{rel}:{lineno}: personal hostname — replace it with a box-a/box-b placeholder"
                )
            for ip in _IPV4.findall(line):
                if not _allowed_ip(ip, line):
                    problems.append(
                        f"{rel}:{lineno}: {ip} is not a placeholder — use TEST-NET "
                        "(203.0.113.0/24, 198.51.100.0/24, or 192.0.2.0/24)"
                    )
            for host in _URL.findall(line):
                if not _allowed_host(host):
                    problems.append(
                        f"{rel}:{lineno}: URL host {host!r} is not a placeholder — "
                        "use box-a/box-b, localhost, or TEST-NET"
                    )
    assert not problems, "privacy tree guard failed:\n" + "\n".join(problems)

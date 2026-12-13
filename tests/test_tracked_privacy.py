"""Structural privacy checks for files that can enter the public tree."""
from __future__ import annotations

import hashlib
import ipaddress
import re
import subprocess
from pathlib import Path
from urllib.parse import urlsplit


REPO_ROOT = Path(__file__).resolve().parents[1]
IPV4_RE = re.compile(r"(?<![0-9.])(?:[0-9]{1,3}\.){3}[0-9]{1,3}(?![0-9.])")
TOKEN_RE = re.compile(r"[A-Za-z0-9_-]+")
ALLOWED_NETWORKS = (
    ipaddress.ip_network("127.0.0.0/8"),
    ipaddress.ip_network("203.0.113.0/24"),
    ipaddress.ip_network("::1/128"),
    ipaddress.ip_network("2001:db8::/32"),
)
IPV6_RE = re.compile(
    r"(?<![0-9A-Fa-f:])[0-9A-Fa-f]{1,4}(?::[0-9A-Fa-f]{0,4}){2,7}"
    r"(?![0-9A-Fa-f:])"
)
URL_RE = re.compile(r"\b[a-zA-Z][a-zA-Z0-9+.-]*://[^\s'\"`)>]+")
HOST_PORT_RE = re.compile(r"\b([A-Za-z][A-Za-z0-9.-]{3,}):[1-9]\d{1,4}\b")
HOST_ASSIGN_RE = re.compile(
    r"(?im)^\s*(?:-\s*)?(?:host|hostname)\s*(?:"
    r"=\s*['\"`]([A-Za-z][A-Za-z0-9.-]*)|"
    r":\s*['\"`]?([A-Za-z][A-Za-z0-9.-]*))"
)
ALLOWED_PUBLIC_OR_PLACEHOLDER_HOSTS = frozenset({
    "box",
    "example.invalid",
    "f",
    "github.com",
    "h",
    "j",
    "laptop-hostname",
    "localhost",
    "placeholder.invalid",
    "t",
    "w",
    "x",
})
SOURCE_REFERENCE_SUFFIXES = frozenset({
    ".cfg", ".ini", ".json", ".md", ".py", ".toml", ".txt", ".yaml", ".yml",
})

# Hashes keep the actual private identifiers out of the guard that bans them.
FORBIDDEN_TOKEN_HASHES = frozenset({
    "afac327e73694e68c02f5c62f3bc0bcf0f239744ff12921e781487a0f9b3d5d0",
    "e237e6b606fec77f3641a86cb37c7d990798306b90141b288221dafdc8d9d33d",
    "48e1112588be163ac313293a056a6c9ab6070b35c74272f54e7e0e3b57cee8fb",
})


def test_privacy_scanner_rejects_unseen_ipv6_and_private_hosts():
    private_ipv6 = "fd00" + "::beef"
    private_host = "secret-" + "workstation-99"
    private_fqdn = "device." + "tailnet-name.ts.net"
    unknown_fqdn = "private-host." + "example.com"
    samples = [
        private_ipv6,
        f"http://{private_host}:1234/v1",
        f"http://{private_fqdn}:443/v1",
        f"http://{unknown_fqdn}:80/v1",
        f"{private_host}:22",
        f"hostname: {private_host}",
    ]
    for sample in samples:
        assert _privacy_violations(Path("synthetic.txt"), sample)


def _tracked_files() -> list[Path]:
    result = subprocess.run(
        ["git", "ls-files", "-z"], cwd=REPO_ROOT, check=True,
        capture_output=True,
    )
    return [REPO_ROOT / p.decode() for p in result.stdout.split(b"\0") if p]


def _host_is_private(host: str) -> bool:
    host = host.strip("[]").rstrip(".").lower()
    if "<" in host or "{" in host:
        return False
    try:
        address = ipaddress.ip_address(host)
    except ValueError:
        return host not in ALLOWED_PUBLIC_OR_PLACEHOLDER_HOSTS
    return not any(address in network for network in ALLOWED_NETWORKS)


def _privacy_violations(path: Path, text: str) -> list[str]:
    violations: list[str] = []
    for match in IPV4_RE.finditer(text):
        address = ipaddress.ip_address(match.group())
        if not any(address in network for network in ALLOWED_NETWORKS):
            violations.append(f"{path}: disallowed IPv4 literal")
    for match in IPV6_RE.finditer(text):
        try:
            address = ipaddress.ip_address(match.group())
        except ValueError:
            continue
        if not any(address in network for network in ALLOWED_NETWORKS):
            violations.append(f"{path}: disallowed IPv6 literal")
    for match in URL_RE.finditer(text):
        host = urlsplit(match.group()).hostname
        if host and _host_is_private(host):
            violations.append(f"{path}: private URL hostname")
    for match in HOST_PORT_RE.finditer(text):
        host = match.group(1)
        if any(host.lower().endswith(suffix) for suffix in SOURCE_REFERENCE_SUFFIXES):
            continue
        if _host_is_private(host):
            violations.append(f"{path}: private hostname with port")
    for match in HOST_ASSIGN_RE.finditer(text):
        host = match.group(1) or match.group(2)
        if _host_is_private(host):
            violations.append(f"{path}: private hostname assignment")

    searchable = f"{path}\n{text}".lower()
    for token in TOKEN_RE.findall(searchable):
        digest = hashlib.sha256(token.encode()).hexdigest()
        if digest in FORBIDDEN_TOKEN_HASHES:
            violations.append(f"{path}: private device token")
    return violations


def test_tracked_tree_contains_no_private_network_or_device_identifiers():
    violations: list[str] = []
    for path in _tracked_files():
        if not path.is_file():
            continue
        try:
            text = path.read_text(encoding="utf-8")
        except UnicodeDecodeError:
            continue
        violations.extend(_privacy_violations(path.relative_to(REPO_ROOT), text))
    assert not violations, "\n".join(sorted(set(violations)))

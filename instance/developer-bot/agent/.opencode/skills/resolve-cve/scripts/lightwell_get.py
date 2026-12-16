#!/usr/bin/env python3
"""Fetch Lightwell index/artifact paths through the authenticated services gateway.

The script keeps Lightwell credentials out of the sandbox. It sends only the
OpenShell placeholder bearer to the services gateway; the proxy injects
Lightwell credentials on the upstream packages.redhat.com request.
"""

from __future__ import annotations

import os
import re
import shutil
import subprocess
import sys
import tempfile
from pathlib import Path
from urllib.parse import urlsplit


EXECUTOR_URL_RE = re.compile(r"https://[a-zA-Z0-9.-]+(?::[0-9]+)?/executor/execute")
HOST_LABEL_RE = re.compile(r"[a-zA-Z0-9](?:[a-zA-Z0-9-]{0,61}[a-zA-Z0-9])?")
EXECUTOR_TOKEN_RE = re.compile(r"openshell:resolve:env:[A-Za-z0-9_]+\Z")
LIGHTWELL_PREFIXES = (
    "/packages-redhat/lightwell/python/validated/",
    "/packages-redhat/api/pypi/",
    "/packages-redhat/api/pulp-content/",
)


def gateway_origin() -> str:
    endpoint = os.environ.get("EXECUTOR_HTTP_URL", "")
    if not EXECUTOR_URL_RE.fullmatch(endpoint):
        raise SystemExit("Expected the HTTPS services gateway executor endpoint")
    try:
        route = urlsplit(endpoint)
        hostname = route.hostname or ""
        if route.port == 0 or not all(HOST_LABEL_RE.fullmatch(label) for label in hostname.split(".")):
            raise ValueError
    except ValueError:
        raise SystemExit("Invalid services gateway origin") from None
    return f"https://{route.netloc}"


def executor_token() -> str:
    token = os.environ.get("EXECUTOR_TOKEN", "")
    if not EXECUTOR_TOKEN_RE.fullmatch(token):
        raise SystemExit("Missing or invalid OpenShell executor placeholder")
    return token


def validate_path(path: str) -> None:
    if not path.startswith(LIGHTWELL_PREFIXES):
        raise SystemExit("Expected a gateway-relative Lightwell path")


def temporary_path_for(output: Path) -> Path:
    parent = output.parent if str(output.parent) else Path(".")
    fd, temporary = tempfile.mkstemp(prefix=f"{output.name}.", dir=parent)
    os.close(fd)
    return Path(temporary)


def fetch(path: str, output: Path) -> None:
    origin = gateway_origin()
    token = executor_token()
    validate_path(path)

    temporary = temporary_path_for(output)
    curl = os.environ.get("LIGHTWELL_CURL_BIN", "/usr/bin/curl")
    args = [
        curl,
        "--disable",
        "--silent",
        "--show-error",
        "--globoff",
        "--proto",
        "=https",
        "--proto-redir",
        "=https",
        "--location",
        "--max-redirs",
        "5",
        "--connect-timeout",
        "15",
        "--max-time",
        "120",
        "--header",
        f"Authorization: Bearer {token}",
        "--output",
        str(temporary),
        "--write-out",
        "%{http_code} %{url_effective}",
        "--url",
        f"{origin}{path}",
    ]

    try:
        result = subprocess.run(args, check=False, text=True, stdout=subprocess.PIPE, stderr=subprocess.PIPE)
        if result.stderr:
            sys.stderr.write(result.stderr)
        response = result.stdout
        status, _, effective_url = response.partition(" ")
        if result.returncode == 0 and status == "200":
            if effective_url.startswith(f"{origin}/packages-redhat/"):
                shutil.move(str(temporary), output)
                return
            print("Lightwell gateway redirected outside its package paths", file=sys.stderr)
        else:
            print(f"Lightwell gateway download failed (HTTP {status or 'curl-error'})", file=sys.stderr)
    finally:
        temporary.unlink(missing_ok=True)

    raise SystemExit(1)


def main(argv: list[str]) -> int:
    if len(argv) != 3:
        print(f"Usage: {argv[0]} <gateway-relative-lightwell-path> <output-file>", file=sys.stderr)
        return 2
    fetch(argv[1], Path(argv[2]))
    return 0


if __name__ == "__main__":
    raise SystemExit(main(sys.argv))

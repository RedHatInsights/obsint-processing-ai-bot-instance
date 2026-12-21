#!/usr/bin/env python3
"""Fetch or probe Lightwell paths through the authenticated services gateway.

The script keeps Lightwell credentials out of the sandbox. It sends only the
OpenShell placeholder bearer to the services gateway; the proxy injects
Lightwell credentials on the upstream packages.redhat.com request. Diagnostics
redact placeholder bearers so helper output can be copied into task evidence.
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
PLACEHOLDER_PREFIX = "openshell:" + "resolve:" + "env:"
EXECUTOR_TOKEN_RE = re.compile(re.escape(PLACEHOLDER_PREFIX) + r"[A-Za-z0-9_]+\Z")
REDACT_RE = re.compile(r"(Bearer\s+)?" + re.escape(PLACEHOLDER_PREFIX) + r"[A-Za-z0-9_]+", re.IGNORECASE)
AUTH_HEADER_RE = re.compile(r"(?im)^(authorization|proxy-authorization):.*$")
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


def redact(text: str) -> str:
    text = REDACT_RE.sub("[redacted credential placeholder]", text)
    return AUTH_HEADER_RE.sub(r"\1: [redacted]", text)


def temporary_path_for(output: Path) -> Path:
    parent = output.parent if str(output.parent) else Path(".")
    fd, temporary = tempfile.mkstemp(prefix=f"{output.name}.", dir=parent)
    os.close(fd)
    return Path(temporary)


def curl_command(path: str, output: Path, *, write_out: str = "%{http_code} %{url_effective}") -> list[str]:
    origin = gateway_origin()
    token = executor_token()
    validate_path(path)

    curl = os.environ.get("LIGHTWELL_CURL_BIN", "/usr/bin/curl")
    return [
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
        str(output),
        "--write-out",
        write_out,
        "--url",
        f"{origin}{path}",
    ]


def run_curl(args: list[str]) -> tuple[int, str, str]:
    result = subprocess.run(args, check=False, text=True, stdout=subprocess.PIPE, stderr=subprocess.PIPE)
    if result.stderr:
        sys.stderr.write(redact(result.stderr))
    status, _, effective_url = redact(result.stdout).partition(" ")
    return result.returncode, status.strip(), effective_url.strip()


def fetch(path: str, output: Path) -> None:
    origin = gateway_origin()
    temporary = temporary_path_for(output)
    args = curl_command(path, temporary)

    try:
        returncode, status, effective_url = run_curl(args)
        if returncode == 0 and status == "200":
            if effective_url.startswith(f"{origin}/packages-redhat/"):
                shutil.move(str(temporary), output)
                return
            print("Lightwell gateway redirected outside its package paths", file=sys.stderr)
        else:
            print(f"Lightwell gateway download failed (HTTP {status or 'curl-error'})", file=sys.stderr)
    finally:
        temporary.unlink(missing_ok=True)

    raise SystemExit(1)


def probe(path: str) -> None:
    origin = gateway_origin()
    args = curl_command(
        path,
        Path(os.devnull),
        write_out="%{http_code} %{url_effective}",
    )
    # Avoid downloading full artifacts. Some servers ignore Range, but output is
    # discarded and only sanitized status diagnostics are returned.
    args[args.index("--url") : args.index("--url")] = ["--range", "0-0"]
    returncode, status, effective_url = run_curl(args)
    if returncode == 0 and status in {"200", "206"}:
        if effective_url.startswith(f"{origin}/packages-redhat/"):
            print(f"Lightwell probe succeeded (HTTP {status})")
            return
        print("Lightwell gateway redirected outside its package paths", file=sys.stderr)
    else:
        print(f"Lightwell gateway probe failed (HTTP {status or 'curl-error'})", file=sys.stderr)
    raise SystemExit(1)


def main(argv: list[str]) -> int:
    if len(argv) == 3 and argv[1] == "probe":
        probe(argv[2])
        return 0
    if len(argv) == 4 and argv[1] in {"get", "fetch"}:
        fetch(argv[2], Path(argv[3]))
        return 0
    if len(argv) == 3:
        # Backward-compatible download form retained for existing guidance/tests.
        fetch(argv[1], Path(argv[2]))
        return 0
    print(
        f"Usage: {argv[0]} probe <gateway-relative-lightwell-path>\n"
        f"       {argv[0]} get <gateway-relative-lightwell-path> <output-file>\n"
        f"       {argv[0]} <gateway-relative-lightwell-path> <output-file>",
        file=sys.stderr,
    )
    return 2


if __name__ == "__main__":
    raise SystemExit(main(sys.argv))

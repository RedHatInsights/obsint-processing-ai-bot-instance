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
import sys
import tempfile
from pathlib import Path
from typing import BinaryIO, Protocol
from urllib.error import HTTPError, URLError
from urllib.parse import urljoin, urlsplit
from urllib.request import HTTPRedirectHandler, Request, build_opener


EXECUTOR_URL_RE = re.compile(r"https://[a-zA-Z0-9.-]+(?::[0-9]+)?/executor/execute")
HOST_LABEL_RE = re.compile(r"[a-zA-Z0-9](?:[a-zA-Z0-9-]{0,61}[a-zA-Z0-9])?")
EXECUTOR_TOKEN_RE = re.compile(r"openshell:resolve:env:[A-Za-z0-9_]+\Z")
LIGHTWELL_PREFIXES = (
    "/packages-redhat/lightwell/python/validated/",
    "/packages-redhat/api/pypi/",
    "/packages-redhat/api/pulp-content/",
)
REDIRECT_STATUSES = {301, 302, 303, 307, 308}
MAX_REDIRECTS = 5
TIMEOUT_SECONDS = 120


class ResponseLike(Protocol):
    code: int
    headers: object

    def getcode(self) -> int: ...
    def geturl(self) -> str: ...
    def read(self, size: int = -1) -> bytes: ...
    def close(self) -> None: ...


class OpenerLike(Protocol):
    def open(self, request: Request, timeout: int) -> ResponseLike: ...


class NoRedirect(HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):  # noqa: ANN001
        return None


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


def get_header(headers: object, name: str) -> str:
    getter = getattr(headers, "get", None)
    if callable(getter):
        value = getter(name)
        return "" if value is None else str(value)
    if isinstance(headers, dict):
        value = headers.get(name)
        return "" if value is None else str(value)
    return ""


def status_of(response: ResponseLike) -> int:
    code = response.getcode() if hasattr(response, "getcode") else response.code
    return int(code)


def response_url(response: ResponseLike, fallback: str) -> str:
    geturl = getattr(response, "geturl", None)
    if callable(geturl):
        return str(geturl())
    return fallback


def open_no_redirect() -> OpenerLike:
    return build_opener(NoRedirect)


def request_for(url: str, token: str) -> Request:
    return Request(url, headers={"Authorization": f"Bearer {token}"}, method="GET")


def copy_response(response: ResponseLike, output: Path) -> None:
    temporary = temporary_path_for(output)
    try:
        with temporary.open("wb") as handle:
            copy_stream(response, handle)
        shutil.move(str(temporary), output)
    finally:
        temporary.unlink(missing_ok=True)


def copy_stream(response: ResponseLike, handle: BinaryIO) -> None:
    while True:
        chunk = response.read(1024 * 1024)
        if not chunk:
            break
        handle.write(chunk)


def fetch(path: str, output: Path, opener: OpenerLike | None = None) -> None:
    origin = gateway_origin()
    token = executor_token()
    validate_path(path)

    client = opener or open_no_redirect()
    url = f"{origin}{path}"
    for _ in range(MAX_REDIRECTS + 1):
        try:
            response = client.open(request_for(url, token), timeout=TIMEOUT_SECONDS)
        except HTTPError as err:
            response = err
        except URLError as err:
            print(f"Lightwell gateway download failed ({err.reason})", file=sys.stderr)
            raise SystemExit(1) from None

        try:
            status = status_of(response)
            effective_url = response_url(response, url)
            if status == 200:
                if effective_url.startswith(f"{origin}/packages-redhat/"):
                    copy_response(response, output)
                    return
                print("Lightwell gateway redirected outside its package paths", file=sys.stderr)
                raise SystemExit(1)
            if status in REDIRECT_STATUSES:
                location = get_header(response.headers, "Location")
                redirected = urljoin(effective_url, location)
                if not redirected.startswith(f"{origin}/packages-redhat/"):
                    print("Lightwell gateway redirected outside its package paths", file=sys.stderr)
                    raise SystemExit(1)
                url = redirected
                continue
            print(f"Lightwell gateway download failed (HTTP {status})", file=sys.stderr)
            raise SystemExit(1)
        finally:
            response.close()

    print("Lightwell gateway download failed (too many redirects)", file=sys.stderr)
    raise SystemExit(1)


def main(argv: list[str]) -> int:
    if len(argv) != 3:
        print(f"Usage: {argv[0]} <gateway-relative-lightwell-path> <output-file>", file=sys.stderr)
        return 2
    fetch(argv[1], Path(argv[2]))
    return 0


if __name__ == "__main__":
    raise SystemExit(main(sys.argv))

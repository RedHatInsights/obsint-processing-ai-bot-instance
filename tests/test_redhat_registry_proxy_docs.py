"""Pin the sandbox Skopeo gateway configuration in the resolve-cve reference.

Docs-only contract: the rendered shell snippets must stay syntactically valid,
and the two access modes must remain distinguishable — the legacy in-cluster
flow (``EXECUTOR_ADDR`` → internal ``:8451``, ``insecure = true``, no
dispatcher token) and the dispatcher-sandbox mirror flow (bare HTTPS gateway
origin, scheme-less ``location`` with the ``/registry.redhat.io`` prefix, the
``EXECUTOR_TOKEN`` placeholder bearer, and preserved signature
verification). No network, credentials, or containers are needed.
"""

from __future__ import annotations

import os
import re
import subprocess
from pathlib import Path

import pytest

REPOSITORY_ROOT = Path(__file__).resolve().parents[1]
DOC_PATH = (
    REPOSITORY_ROOT
    / "instance"
    / "developer-bot"
    / "agent"
    / ".opencode"
    / "skills"
    / "resolve-cve"
    / "reference"
    / "redhat-registry-proxy.md"
)
PLACEHOLDER = "openshell:resolve:env:BOT_MEMORY_TOKEN"


def _doc() -> str:
    return DOC_PATH.read_text()


def _section(text: str, start: str, end: str) -> str:
    after = text.split(start, 1)[1]
    return after.split(end, 1)[0]


def _parseable(block: str) -> str:
    """Replace ``<...>`` fill-in placeholders so bash -n can parse the snippet.

    The document's placeholder convention (e.g. ``<task scratch directory>``,
    ``<namespace>/<repo>:<tag>``) is not valid shell. Comment and heredoc
    marker lines are left untouched.
    """
    lines = []
    for line in block.splitlines():
        if line.lstrip().startswith("#") or "<<" in line:
            lines.append(line)
        else:
            lines.append(re.sub(r"<[^<>\s][^<>]*>", "PLACEHOLDER", line))
    return "\n".join(lines) + "\n"


def test_bash_snippets_are_valid_shell() -> None:
    blocks = re.findall(r"```bash\n(.*?)```", _doc(), re.DOTALL)
    assert len(blocks) >= 5
    for index, block in enumerate(blocks):
        result = subprocess.run(
            ["bash", "-n"],
            input=_parseable(block),
            text=True,
            capture_output=True,
            check=False,
        )
        assert result.returncode == 0, f"snippet {index} failed bash -n: {result.stderr}"


def test_sandbox_mirror_location_and_placeholder_bearer() -> None:
    text = _doc()
    sandbox = _section(text, "### Dispatcher sandbox", "## Inspect and scan")
    assert 'location = "${gateway_host}/registry.redhat.io"' in sandbox
    assert "https://" not in re.search(
        r"location = \"([^\"]+)\"", sandbox
    ).group(1), "mirror location must stay scheme-less"
    assert '--src-registry-token "$EXECUTOR_TOKEN"' in sandbox
    assert '--registry-token "$EXECUTOR_TOKEN"' in sandbox
    assert PLACEHOLDER not in sandbox


def _sandbox_setup(scratch: Path, **environment: str) -> subprocess.CompletedProcess:
    sandbox = _section(_doc(), "### Dispatcher sandbox", "## Inspect and scan")
    block = re.search(r"```bash\n(.*?)```", sandbox, re.DOTALL).group(1)
    block = re.sub(r"^scratch=.*$", 'scratch="$1"', block, flags=re.MULTILINE)
    return subprocess.run(
        ["bash", "-c", block, "registry-setup", str(scratch)],
        env={"PATH": os.environ["PATH"], **environment},
        text=True, capture_output=True, check=False,
    )


@pytest.mark.parametrize("proxy_url", ["", "https://team.example.test/", "https://other.example.test"])
def test_sandbox_uses_runtime_gateway_and_forwarded_placeholder(tmp_path: Path, proxy_url: str) -> None:
    result = _sandbox_setup(
        tmp_path, PROXY_URL=proxy_url,
        EXECUTOR_HTTP_URL="https://team.example.test:8454/executor/execute",
        EXECUTOR_TOKEN=PLACEHOLDER,
    )
    assert result.returncode == 0, result.stderr
    conf = (tmp_path / "registries.conf.d/90-rehor-redhat.conf").read_text()
    assert 'location = "team.example.test:8454/registry.redhat.io"' in conf
    assert "other.example.test" not in conf
    assert PLACEHOLDER not in result.stdout + result.stderr + conf
    signature = (tmp_path / "registries.d/team-redhat-gateway.yaml").read_text()
    assert "https://team.example.test:8454/registry.redhat.io/containers/sigstore" in signature


@pytest.mark.parametrize("endpoint", [
    "", "http://team.example.test/executor/execute", "https://team.example.test/",
    "https://team.example.test/executor/execute/", "https://user:secret@team.example.test/executor/execute",
    "https://team.example.test/executor/execute?token=secret", "https://team.example.test/executor/execute#x",
    "https://team.example.test:0/executor/execute", "https://team.example.test:65536/executor/execute",
    "https://team.example.test:/executor/execute", "https://team..example.test/executor/execute",
    "https://team.example.test\\other/executor/execute", "https://team.example.test/executor/execute\n",
])
def test_sandbox_rejects_invalid_runtime_gateway(tmp_path: Path, endpoint: str) -> None:
    scratch = tmp_path / "scratch"
    result = _sandbox_setup(scratch, EXECUTOR_HTTP_URL=endpoint, EXECUTOR_TOKEN=PLACEHOLDER)
    assert result.returncode != 0
    assert "secret" not in result.stdout + result.stderr
    assert not scratch.exists()


@pytest.mark.parametrize("reference", ["executor", "memory_token", "BOT_MEMORY_TOKEN", "_provider42", "0"])
def test_sandbox_accepts_runtime_placeholder_reference_names(tmp_path: Path, reference: str) -> None:
    token = "openshell:resolve:env:" + reference
    result = _sandbox_setup(tmp_path, EXECUTOR_HTTP_URL="https://team.example.test/executor/execute",
                            EXECUTOR_TOKEN=token)
    assert result.returncode == 0, result.stderr
    assert token not in result.stdout + result.stderr
    for path in tmp_path.rglob("*"):
        if path.is_file():
            assert token not in path.read_text()


@pytest.mark.parametrize("token", [
    "", "actual-token-is-not-allowed", PLACEHOLDER + "\n", PLACEHOLDER + "\r",
    PLACEHOLDER + " trailing", " " + PLACEHOLDER, "Bearer " + PLACEHOLDER,
    "openshell:resolve:env:", "openshell:resolve:env:has-dash",
    "openshell:resolve:env:name/extra", "openshell:resolve:env:name:extra",
    "openshell:resolve:env:name\t", "openshell:resolve:env:mémoire",
])
def test_sandbox_rejects_missing_or_nonplaceholder_executor_token(tmp_path: Path, token: str) -> None:
    scratch = tmp_path / "scratch"
    result = _sandbox_setup(scratch, EXECUTOR_HTTP_URL="https://team.example.test/executor/execute",
                            EXECUTOR_TOKEN=token, BOT_MEMORY_TOKEN=PLACEHOLDER)
    assert result.returncode != 0
    assert "EXECUTOR_TOKEN placeholder is missing or unexpected" in result.stderr
    assert "actual-token-is-not-allowed" not in result.stdout + result.stderr
    assert not scratch.exists()


def test_sandbox_section_preserves_signature_verification() -> None:
    text = _doc()
    sandbox = _section(text, "### Dispatcher sandbox", "## Inspect and scan")
    conf = re.search(
        r'90-rehor-redhat\.conf" <<EOF\n(.*?)EOF', sandbox, re.DOTALL
    ).group(1)
    assert "insecure" not in conf, "sandbox mirror must use verified HTTPS"
    sigstore = re.search(r"sigstore: (\S+)", sandbox).group(1)
    assert sigstore == "https://${gateway_host}/registry.redhat.io/containers/sigstore"
    # The gateway sigstore route requirement stays documented, not bypassed.
    assert "/registry.redhat.io/containers/sigstore/registry.redhat.io/**" in sandbox
    assert "A signature was required, but no signature exists" in sandbox


def test_legacy_flow_remains_unchanged() -> None:
    text = _doc()
    legacy = _section(text, "### Legacy in-cluster bot", "### Dispatcher sandbox")
    assert "proxy_host=${EXECUTOR_ADDR:?Executor Service address is required}" in legacy
    assert 'location = "${proxy_host}:8451"' in legacy
    assert "insecure = true" in legacy
    assert "sigstore: https://registry.redhat.io/containers/sigstore" in legacy
    assert "BOT_MEMORY_TOKEN" not in legacy
    # Every insecure flag in the document belongs to the legacy Service hop.
    assert text.count("insecure = true") == legacy.count("insecure = true")

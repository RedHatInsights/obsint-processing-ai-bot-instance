import os
from pathlib import Path
import subprocess

import pytest
import yaml

ROOT = Path(__file__).resolve().parents[1]
INSTANCE = ROOT / "instance/developer-bot/agent/instance.yaml"
README = ROOT / "README.md"
GATEWAY_DOC = ROOT / "docs/obsint-proxy-gateway.md"
CVE_WORKFLOW = ROOT / "instance/developer-bot/agent/.opencode/skills/cve-workflow/SKILL.md"
RULES_REF = ROOT / "instance/developer-bot/agent/.opencode/skills/resolve-cve/reference/rules-containers-public.md"
LIGHTWELL_HELPER = ROOT / "instance/developer-bot/agent/.opencode/skills/resolve-cve/scripts/lightwell_get.py"
GATEWAY = "https://services.example.test:8443"
EXECUTOR = f"{GATEWAY}/executor/execute"
PLACEHOLDER = "openshell:resolve:env:BOT_MEMORY_TOKEN"
INDEX_PATH = "/packages-redhat/lightwell/python/validated/simple/example/"
ARTIFACT_PATH = "/packages-redhat/api/pulp-content/lightwell/python/validated/example.whl"


def test_lightwell_credentials_stay_out_of_sandbox_env() -> None:
    config = yaml.safe_load(INSTANCE.read_text())
    sandbox_env = config["sandbox"]["env"]

    assert "LIGHTWELL_USERNAME" not in sandbox_env
    assert "LIGHTWELL_TOKEN" not in sandbox_env
    assert "UV_INDEX_LIGHTWELL_USERNAME" not in sandbox_env
    assert "UV_INDEX_LIGHTWELL_PASSWORD" not in sandbox_env


def test_lightwell_curl_is_profile_declared_network_client() -> None:
    config = yaml.safe_load(INSTANCE.read_text())

    assert config["sandbox"]["binaries"] == ["/usr/bin/curl"]


def test_lightwell_guidance_uses_proxy_gateway_index() -> None:
    guidance = [p.read_text() for p in (README, GATEWAY_DOC, CVE_WORKFLOW, RULES_REF)]
    combined = "\n".join(guidance)
    assert all("Lightwell artifact downloads" in text for text in guidance)
    assert "sandbox.binaries" in combined
    assert "lightwell_get.py" in combined
    assert "Rehor #786" not in combined
    assert "oauth-proxy admits it" in combined
    assert "proxy strips that sandbox bearer" in combined
    assert "$EXECUTOR_HTTP_URL/packages-redhat/" not in combined
    assert "UV_INDEX_LIGHTWELL_USERNAME" not in combined
    assert "UV_INDEX_LIGHTWELL_PASSWORD" not in combined


def test_lightwell_helper_is_executable() -> None:
    assert LIGHTWELL_HELPER.is_file()
    assert LIGHTWELL_HELPER.stat().st_mode & 0o111


def test_lightwell_helper_source_does_not_expose_placeholder_literal() -> None:
    assert PLACEHOLDER.rsplit(":", 1)[0] + ":" not in LIGHTWELL_HELPER.read_text()


def run_lightwell_get(
    scratch: Path,
    path: str,
    *,
    command: str | None = None,
    executor: str = EXECUTOR,
    token: str = PLACEHOLDER,
    status: str = "200",
    effective_url: str = "",
    stderr: str = "",
) -> subprocess.CompletedProcess[str]:
    curl = scratch / "curl"
    curl.write_text(
        "#!/bin/bash\n"
        "printf '%s\\n' \"$@\" > \"$CURL_LOG\"\n"
        "while [[ $# -gt 0 ]]; do\n"
        "  case \"$1\" in --output) shift; printf 'response body' > \"$1\" ;;\n"
        "    --url) shift; url=\"$1\" ;; esac\n"
        "  shift\n"
        "done\n"
        "printf '%s' \"$CURL_STDERR\" >&2\n"
        "printf '%s %s' \"$STATUS\" \"${EFFECTIVE_URL:-$url}\"\n"
    )
    curl.chmod(0o700)
    args = ["python3", str(LIGHTWELL_HELPER)]
    if command is not None:
        args.append(command)
    args.extend([path] if command == "probe" else [path, str(scratch / "output")])
    return subprocess.run(
        args,
        text=True,
        capture_output=True,
        env={
            "PATH": os.environ["PATH"],
            "EXECUTOR_HTTP_URL": executor,
            "EXECUTOR_TOKEN": token,
            "LIGHTWELL_CURL_BIN": str(curl),
            "CURL_LOG": str(scratch / "curl-args"),
            "STATUS": status,
            "EFFECTIVE_URL": effective_url,
            "CURL_STDERR": stderr,
        },
        check=False,
    )


@pytest.mark.parametrize("path", [INDEX_PATH, ARTIFACT_PATH])
def test_lightwell_curl_uses_gateway_origin_and_bearer(tmp_path: Path, path: str) -> None:
    result = run_lightwell_get(tmp_path, path)

    assert result.returncode == 0, result.stderr
    args = (tmp_path / "curl-args").read_text().splitlines()
    assert args[0] == "--disable"
    assert args[args.index("--header") + 1] == f"Authorization: Bearer {PLACEHOLDER}"
    assert args[args.index("--url") + 1] == GATEWAY + path
    assert "--location" in args
    assert "--location-trusted" not in args
    assert (tmp_path / "output").read_text() == "response body"
    assert PLACEHOLDER not in result.stdout + result.stderr


@pytest.mark.parametrize("status", ["200", "206"])
def test_lightwell_probe_uses_range_and_redacts_stderr(tmp_path: Path, status: str) -> None:
    result = run_lightwell_get(
        tmp_path,
        ARTIFACT_PATH,
        command="probe",
        status=status,
        stderr=f"Authorization: Bearer {PLACEHOLDER}",
    )

    assert result.returncode == 0, result.stderr
    args = (tmp_path / "curl-args").read_text().splitlines()
    assert args[args.index("--url") + 1] == GATEWAY + ARTIFACT_PATH
    assert args[args.index("--range") + 1] == "0-0"
    assert not (tmp_path / "output").exists()
    assert "Lightwell probe succeeded" in result.stdout
    assert PLACEHOLDER not in result.stdout + result.stderr
    assert "[redacted" in result.stderr


@pytest.mark.parametrize("settings", [
    {"executor": f"{EXECUTOR}/packages-redhat/"},
    {"executor": "https://user:secret@services.example.test/executor/execute"},
    {"token": "actual-token-is-not-allowed"},
    {"token": PLACEHOLDER + "\n"},
    {"path": "https://unrelated.example.test/package.whl"},
])
def test_lightwell_rejects_invalid_gateway_path_or_token(tmp_path: Path, settings: dict[str, str]) -> None:
    result = run_lightwell_get(tmp_path, **({"path": INDEX_PATH} | settings))

    assert result.returncode != 0
    assert not (tmp_path / "curl-args").exists()
    assert not (tmp_path / "output").exists()
    assert "actual-token" not in result.stdout + result.stderr


@pytest.mark.parametrize(("status", "effective_url"), [
    ("403", ""),
    ("200", f"{GATEWAY}/oauth/sign_in"),
    ("200", f"https://unrelated.example.test{ARTIFACT_PATH}"),
])
def test_lightwell_keeps_failed_downloads_out_of_output(tmp_path: Path, status: str, effective_url: str) -> None:
    output = tmp_path / "output"
    output.write_text("previous file")
    result = run_lightwell_get(tmp_path, ARTIFACT_PATH, status=status, effective_url=effective_url)

    assert result.returncode != 0
    assert output.read_text() == "previous file"
    assert not list(tmp_path.glob("output.*"))
    assert ("HTTP 403" if status == "403" else "redirected outside") in result.stderr


def test_lightwell_probe_failure_has_no_output_file(tmp_path: Path) -> None:
    result = run_lightwell_get(tmp_path, ARTIFACT_PATH, command="probe", status="403")

    assert result.returncode != 0
    assert not (tmp_path / "output").exists()
    assert "probe failed (HTTP 403)" in result.stderr

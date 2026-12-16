import importlib.util
import io
from pathlib import Path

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


def load_lightwell_helper():
    spec = importlib.util.spec_from_file_location("lightwell_get", LIGHTWELL_HELPER)
    assert spec and spec.loader
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


class FakeResponse:
    def __init__(self, status: int, url: str, body: bytes = b"response body", headers: dict[str, str] | None = None):
        self.code = status
        self.url = url
        self.body = io.BytesIO(body)
        self.headers = headers or {}
        self.closed = False

    def getcode(self) -> int:
        return self.code

    def geturl(self) -> str:
        return self.url

    def read(self, size: int = -1) -> bytes:
        return self.body.read(size)

    def close(self) -> None:
        self.closed = True


class FakeOpener:
    def __init__(self, responses: list[FakeResponse]):
        self.responses = responses
        self.requests = []
        self.timeouts = []

    def open(self, request, timeout):  # noqa: ANN001
        self.requests.append(request)
        self.timeouts.append(timeout)
        if not self.responses:
            raise AssertionError("unexpected request")
        return self.responses.pop(0)


def test_lightwell_credentials_stay_out_of_sandbox_env() -> None:
    config = yaml.safe_load(INSTANCE.read_text())
    sandbox_env = config["sandbox"]["env"]

    assert "LIGHTWELL_USERNAME" not in sandbox_env
    assert "LIGHTWELL_TOKEN" not in sandbox_env
    assert "UV_INDEX_LIGHTWELL_USERNAME" not in sandbox_env
    assert "UV_INDEX_LIGHTWELL_PASSWORD" not in sandbox_env


def test_lightwell_python_is_profile_declared_network_client() -> None:
    config = yaml.safe_load(INSTANCE.read_text())

    assert config["sandbox"]["binaries"] == ["/usr/bin/python3.12"]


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


def run_lightwell_get(
    scratch: Path,
    monkeypatch: pytest.MonkeyPatch,
    path: str,
    *,
    executor: str = EXECUTOR,
    token: str = PLACEHOLDER,
    status: str = "200",
    effective_url: str = "",
) -> tuple[int, FakeOpener]:
    monkeypatch.setenv("EXECUTOR_HTTP_URL", executor)
    monkeypatch.setenv("EXECUTOR_TOKEN", token)
    helper = load_lightwell_helper()
    response_url = effective_url or GATEWAY + path
    opener = FakeOpener([FakeResponse(int(status), response_url)])
    try:
        helper.fetch(path, scratch / "output", opener=opener)
    except SystemExit as exc:
        return exc.code if isinstance(exc.code, int) else 1, opener
    return 0, opener


@pytest.mark.parametrize("path", [INDEX_PATH, ARTIFACT_PATH])
def test_lightwell_helper_uses_gateway_origin_and_bearer(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, path: str
) -> None:
    exit_code, opener = run_lightwell_get(tmp_path, monkeypatch, path)

    assert exit_code == 0
    assert opener.requests[0].full_url == GATEWAY + path
    assert opener.requests[0].get_header("Authorization") == f"Bearer {PLACEHOLDER}"
    assert opener.timeouts == [120]
    assert (tmp_path / "output").read_bytes() == b"response body"


@pytest.mark.parametrize("settings", [
    {"executor": f"{EXECUTOR}/packages-redhat/"},
    {"executor": "https://user:secret@services.example.test/executor/execute"},
    {"token": "actual-token-is-not-allowed"},
    {"token": PLACEHOLDER + "\n"},
    {"path": "https://unrelated.example.test/package.whl"},
])
def test_lightwell_rejects_invalid_gateway_path_or_token(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, settings: dict[str, str]
) -> None:
    exit_code, opener = run_lightwell_get(tmp_path, monkeypatch, **({"path": INDEX_PATH} | settings))

    assert exit_code != 0
    assert opener.requests == []
    assert not (tmp_path / "output").exists()


@pytest.mark.parametrize(("status", "effective_url"), [
    ("403", ""),
    ("200", f"{GATEWAY}/oauth/sign_in"),
    ("200", f"https://unrelated.example.test{ARTIFACT_PATH}"),
])
def test_lightwell_keeps_failed_downloads_out_of_output(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str], status: str, effective_url: str
) -> None:
    output = tmp_path / "output"
    output.write_text("previous file")
    exit_code, _ = run_lightwell_get(tmp_path, monkeypatch, ARTIFACT_PATH, status=status, effective_url=effective_url)

    assert exit_code != 0
    assert output.read_text() == "previous file"
    assert not list(tmp_path.glob("output.*"))
    assert ("HTTP 403" if status == "403" else "redirected outside") in capsys.readouterr().err

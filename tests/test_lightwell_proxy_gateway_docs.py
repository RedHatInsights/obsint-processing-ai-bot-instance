from pathlib import Path

import yaml

ROOT = Path(__file__).resolve().parents[1]
INSTANCE = ROOT / "instance/developer-bot/agent/instance.yaml"
README = ROOT / "README.md"
GATEWAY_DOC = ROOT / "docs/obsint-proxy-gateway.md"
CVE_WORKFLOW = ROOT / "instance/developer-bot/agent/.opencode/skills/cve-workflow/SKILL.md"
RULES_REF = ROOT / "instance/developer-bot/agent/.opencode/skills/resolve-cve/reference/rules-containers-public.md"


def test_lightwell_credentials_stay_out_of_sandbox_env() -> None:
    config = yaml.safe_load(INSTANCE.read_text())
    sandbox_env = config["sandbox"]["env"]

    assert "LIGHTWELL_USERNAME" not in sandbox_env
    assert "LIGHTWELL_TOKEN" not in sandbox_env
    assert "UV_INDEX_LIGHTWELL_USERNAME" not in sandbox_env
    assert "UV_INDEX_LIGHTWELL_PASSWORD" not in sandbox_env


def test_lightwell_guidance_uses_proxy_gateway_index() -> None:
    combined = "\n".join(p.read_text() for p in [README, GATEWAY_DOC, CVE_WORKFLOW, RULES_REF])

    assert "$EXECUTOR_HTTP_URL/packages-redhat/lightwell/python/validated/simple" in combined
    assert "do not pass them through `sandbox.env`" in combined
    assert "Lightwell credentials through `sandbox.env`" in combined
    assert "UV_INDEX_LIGHTWELL_USERNAME" not in combined
    assert "UV_INDEX_LIGHTWELL_PASSWORD" not in combined

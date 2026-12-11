from pathlib import Path

import yaml

ROOT = Path(__file__).resolve().parents[1]
INSTANCE = ROOT / "instance/developer-bot/agent/instance.yaml"
CVE_WORKFLOW = ROOT / "instance/developer-bot/agent/.opencode/skills/cve-workflow/SKILL.md"
RULES_REF = ROOT / "instance/developer-bot/agent/.opencode/skills/resolve-cve/reference/rules-containers-public.md"


def test_lightwell_credentials_are_declared_as_tier2_sandbox_env() -> None:
    config = yaml.safe_load(INSTANCE.read_text())
    sandbox_env = config["sandbox"]["env"]

    assert sandbox_env["LIGHTWELL_USERNAME"] == "${{ secret('obsint-processing-lightwell-python', 'lightwell-username') }}"
    assert sandbox_env["LIGHTWELL_TOKEN"] == "${{ secret('obsint-processing-lightwell-python', 'lightwell-token') }}"
    assert "UV_INDEX_LIGHTWELL_USERNAME" not in sandbox_env
    assert "UV_INDEX_LIGHTWELL_PASSWORD" not in sandbox_env


def test_lightwell_docs_require_in_memory_uv_mapping() -> None:
    combined = CVE_WORKFLOW.read_text() + "\n" + RULES_REF.read_text()

    assert 'UV_INDEX_LIGHTWELL_USERNAME="$LIGHTWELL_USERNAME"' in combined
    assert 'UV_INDEX_LIGHTWELL_PASSWORD="$LIGHTWELL_TOKEN"' in combined
    assert "https://packages.redhat.com/lightwell/python/validated/simple" in combined
    assert "Do not print" in combined
    assert ".netrc" in combined

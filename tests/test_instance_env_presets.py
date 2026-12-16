from pathlib import Path

import yaml


ROOT = Path(__file__).resolve().parents[1]
INSTANCE_ROOT = ROOT / "instance"
ENVS_ROOT = ROOT / "dev-bot" / "presets" / "envs"


def test_instance_envs_are_installable_presets() -> None:
    """Konflux image builds run dev-bot/presets/install-envs.sh.

    Every non-sentinel name listed in instance.yaml `envs` must have an
    install.sh in the current dev-bot submodule. Env presets that only declare
    runtime metadata (for example Slack webhook requirements) must not be listed
    here, because the installer fails closed on missing install scripts.
    """

    missing: list[str] = []
    for path in sorted(INSTANCE_ROOT.glob("*/agent/instance.yaml")):
        config = yaml.safe_load(path.read_text()) or {}
        for env in config.get("envs") or []:
            if not isinstance(env, str) or env.startswith("_"):
                continue
            if not (ENVS_ROOT / env / "install.sh").is_file():
                missing.append(f"{path.relative_to(ROOT)}: {env}")

    assert missing == []

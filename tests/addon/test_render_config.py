import importlib.util
import json
import os
import stat
from pathlib import Path

import pytest
from ruamel.yaml import YAML

ADDON = Path(__file__).resolve().parents[2] / "hermes_household"

OPTIONS = {
    "telegram_bot_token": "123:token",
    "telegram_allowed_users": "111",
    "telegram_group_chats": "",
    "telegram_home_channel": "",
    "llm_base_url": "https://llm.example/v1",
    "llm_api_key": "llm-secret",
    "llm_model": "model",
    "family_calendar_id": "family@group.calendar.example",
    "maintainer_chat_id": "",
    "shadow_mode": True,
    "mail_retention_days": 60,
    "parro_enabled": False,
    "parro_username": "",
    "parro_password": "",
}
PARRO = {"parro_enabled": True, "parro_username": "parent@example.com", "parro_password": "pa ss#word "}


@pytest.fixture
def render(tmp_path, monkeypatch):
    spec = importlib.util.spec_from_file_location("render_config_under_test", ADDON / "render_config.py")
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    paths = {
        "OPTIONS": tmp_path / "options.json",
        "AGENT_DIR": ADDON / "agent",
        "HERMES_HOME": tmp_path / "hermes",
        "HOUSEHOLD_DIR": tmp_path / "household",
        "PARRO_DIR": tmp_path / "household" / "parro",
        "PARRO_ARCHIVE_DIR": tmp_path / "media" / "parro",
        "PARRO_CACHE_DIR": tmp_path / "hermes" / "cache" / "parro",
        "HERMES_UID": os.getuid(),
        "HERMES_GID": os.getgid(),
    }
    for name, value in paths.items():
        monkeypatch.setattr(module, name, value)
    (tmp_path / "media").mkdir()

    def run(**overrides):
        module.OPTIONS.write_text(json.dumps({**OPTIONS, **overrides}), encoding="utf-8")
        module.main()

    module.run = run
    module.root = tmp_path
    return module


def config(render):
    return YAML(typ="safe").load((render.HERMES_HOME / "config.yaml").read_text(encoding="utf-8"))


def test_parro_off_renders_nothing_of_parro(render):
    render.run()
    cfg = config(render)
    assert "parro" not in cfg["mcp_servers"]
    assert cfg["platform_toolsets"]["telegram"] == ["memory", "mcp-household_family"]
    assert "gateway" not in cfg
    assert json.loads((render.HOUSEHOLD_DIR / "settings.json").read_text())["parro"] == {"enabled": False}
    assert not (render.PARRO_DIR / "password").exists()
    assert not render.PARRO_ARCHIVE_DIR.exists()


def test_parro_on_renders_a_read_only_server_and_keeps_the_password_out_of_config(render):
    render.run(**PARRO)
    cfg = config(render)
    server = cfg["mcp_servers"]["parro"]
    assert server["tools"]["include"] == list(render.PARRO_TOOLS)
    assert not any(name.startswith("PARRO_ALLOW_") for name in server["env"])
    assert server["env"]["PARRO_PASSWORD_FILE"] == str(render.PARRO_DIR / "password")
    assert server["env"]["PARRO_TOKEN_FILE"] == str(render.PARRO_DIR / "tokens.json")
    assert cfg["platform_toolsets"]["telegram"] == ["memory", "mcp-household_family", "mcp-parro"]
    assert cfg["gateway"] == {
        "strict": True,
        "trust_recent_files": False,
        "media_delivery_allow_dirs": [str(render.PARRO_ARCHIVE_DIR)],
    }
    password_file = render.PARRO_DIR / "password"
    assert password_file.read_text(encoding="utf-8") == PARRO["parro_password"]
    assert stat.S_IMODE(password_file.stat().st_mode) == 0o600
    assert stat.S_IMODE(render.PARRO_DIR.stat().st_mode) == 0o700
    assert render.PARRO_ARCHIVE_DIR.is_dir()
    for managed in (render.HERMES_HOME / "config.yaml", render.HERMES_HOME / ".env", render.HOUSEHOLD_DIR / "settings.json"):
        assert "pa ss" not in managed.read_text(encoding="utf-8")
    settings = json.loads((render.HOUSEHOLD_DIR / "settings.json").read_text())["parro"]
    assert settings["enabled"] and settings["username"] == "parent@example.com"
    assert settings["password_file"] == str(password_file)


def test_changed_password_removes_the_tokens_and_an_unchanged_one_keeps_them(render):
    render.run(**PARRO)
    tokens = render.PARRO_DIR / "tokens.json"
    tokens.write_text("{}", encoding="utf-8")
    render.run(**PARRO)
    assert tokens.exists()
    render.run(**{**PARRO, "parro_password": "new-password"})
    assert not tokens.exists()
    assert (render.PARRO_DIR / "password").read_text(encoding="utf-8") == "new-password"


def test_turning_parro_off_removes_the_credentials_and_keeps_the_archive(render):
    render.run(**PARRO)
    (render.PARRO_DIR / "tokens.json").write_text("{}", encoding="utf-8")
    (render.PARRO_DIR / "photos.json").write_text("{}", encoding="utf-8")
    (render.PARRO_ARCHIVE_DIR / "kept.md").write_text("x", encoding="utf-8")
    render.run()
    assert not (render.PARRO_DIR / "password").exists()
    assert not (render.PARRO_DIR / "tokens.json").exists()
    assert (render.PARRO_DIR / "photos.json").exists()
    assert (render.PARRO_ARCHIVE_DIR / "kept.md").exists()
    assert "parro" not in config(render)["mcp_servers"]


@pytest.mark.parametrize("missing", ["parro_username", "parro_password"])
def test_parro_on_needs_a_username_and_a_password(render, missing, capsys):
    with pytest.raises(SystemExit):
        render.run(**{**PARRO, missing: ""})
    assert missing in capsys.readouterr().err


def test_parro_on_without_the_media_mapping_says_so(render, capsys):
    (render.root / "media").rmdir()
    with pytest.raises(SystemExit):
        render.run(**PARRO)
    assert "media" in capsys.readouterr().err


def test_the_parro_section_of_the_bot_persona_exists_only_while_parro_is_on(render):
    render.run()
    assert "Parro" not in (render.HERMES_HOME / "SOUL.md").read_text(encoding="utf-8")
    render.run(**PARRO)
    soul = (render.HERMES_HOME / "SOUL.md").read_text(encoding="utf-8")
    assert "## Parro" in soul and "At most 10 photos" in soul and "household assistant" in soul
    render.run()
    assert "## Parro" not in (render.HERMES_HOME / "SOUL.md").read_text(encoding="utf-8")

"""The Parro monitor script end to end, with a fake `parro-client` as a real executable.

The fake client writes what a real `sync` writes: the state file.
"""

import json
import stat
import sys

import pytest
from household_mcp import cli

FAKE_CLIENT = """#!{python}
import json, os, sys
from pathlib import Path
plan = json.loads(Path(os.environ["FAKE_PLAN"]).read_text())
with open(os.environ["FAKE_PLAN"] + ".calls", "a") as log:
    log.write(json.dumps({{"argv": sys.argv[1:], "env": {{k: v for k, v in os.environ.items() if k.startswith(("PARRO_", "PYMUPDF"))}}}}) + "\\n")
if plan.get("exit"):
    print(plan.get("stderr", "boom"), file=sys.stderr)
    sys.exit(plan["exit"])
archive = Path(sys.argv[sys.argv.index("--to") + 1])
archive.mkdir(parents=True, exist_ok=True)
(archive / ".sync-state.json").write_text(json.dumps({{"format": plan.get("format", 1), "entries": plan["entries"]}}))
print(json.dumps({{"problems": ["x.mov: too large"]}}))
"""


def entry(kind, item_id, title="Titel", version=None, present=True):
    return {
        "kind": kind, "item_id": item_id, "version": version or f"2026-11-0{item_id % 9 + 1}T10:00:00.000+01:00|photos=True",
        "title": title, "date": "2026-11-01", "path": f"{kind}s/x-{item_id}.md", "scope": "current",
        "present": present, "groups": [],
    }


class World:
    def __init__(self, tmp_path, monkeypatch):
        self.home = tmp_path / "household"
        self.bin = tmp_path / "bin"
        self.archive = tmp_path / "media" / "parro"
        self.parro_dir = self.home / "parro"
        for folder in (self.home, self.bin, self.parro_dir):
            folder.mkdir(parents=True)
        path = self.bin / "parro-client"
        path.write_text(FAKE_CLIENT.format(python=sys.executable), encoding="utf-8")
        path.chmod(path.stat().st_mode | stat.S_IXUSR)
        self.plan_file = tmp_path / "plan.json"
        (self.home / "settings.json").write_text(json.dumps({
            "parro": {
                "enabled": True, "username": "parent@example.com",
                "password_file": str(self.parro_dir / "password"), "token_file": str(self.parro_dir / "tokens.json"),
                "data_dir": str(tmp_path / "cache"), "archive_dir": str(self.archive), "bin_dir": str(self.bin),
            },
        }), encoding="utf-8")
        monkeypatch.setenv("HOUSEHOLD_DIR", str(self.home))
        monkeypatch.setenv("FAKE_PLAN", str(self.plan_file))
        monkeypatch.setenv("PARRO_ALLOW_RSVP", "1")
        self.entries = {}
        self.plan()

    def plan(self, **extra):
        self.plan_file.write_text(json.dumps({"entries": self.entries, **extra}), encoding="utf-8")

    def add(self, key, title="Titel", **kwargs):
        kind, item_id = key.split(":")
        self.entries[key] = entry(kind, int(item_id), title, **kwargs)
        self.plan()

    def monitor(self, capsys):
        code = cli.main(["parro-monitor"])
        captured = capsys.readouterr()
        return code, captured.out, captured.err


@pytest.fixture
def world(tmp_path, monkeypatch):
    return World(tmp_path, monkeypatch)


def test_snapshot_lists_kind_id_version_and_presence_sorted_and_nothing_else(world, capsys):
    world.add("calendar:20", "SECRET calendar title")
    world.add("announcement:10", "SECRET announcement title", version="2026-10-19T17:19:43.818+02:00|photos=True|incomplete")
    world.add("chat:30", present=False)
    code, out, err = world.monitor(capsys)
    assert code == 0 and err == ""
    assert out.splitlines() == [
        "announcement:10 2026-10-19T17:19:43.818+02:00|photos=True|incomplete present",
        "calendar:20 2026-11-03T10:00:00.000+01:00|photos=True present",
        "chat:30 2026-11-04T10:00:00.000+01:00|photos=True gone",
    ]
    assert "SECRET" not in out


def test_snapshot_is_identical_until_parro_content_changes(world, capsys):
    world.add("announcement:10")
    world.add("calendar:20")
    first = world.monitor(capsys)[1]
    assert world.monitor(capsys)[1] == first
    world.add("calendar:20", version="2026-12-01T09:00:00.000+01:00|photos=True")
    changed = world.monitor(capsys)[1]
    assert changed != first and "calendar:20 2026-12-01T09:00:00.000+01:00|photos=True present" in changed
    world.add("announcement:11")
    assert "announcement:11" in world.monitor(capsys)[1]
    world.add("calendar:20", version="2026-12-01T09:00:00.000+01:00|photos=True", present=False)
    assert "calendar:20 2026-12-01T09:00:00.000+01:00|photos=True gone" in world.monitor(capsys)[1]


def test_a_failing_sync_is_a_nonzero_exit_with_nothing_printed(world, capsys):
    world.add("announcement:10")
    world.plan(exit=3, stderr="Login rejected: password wrong")
    code, out, err = world.monitor(capsys)
    assert code == 1 and out == ""
    assert "household parro-monitor failed" in err and "Login rejected" in err


def test_sync_runs_with_the_credentials_files_and_without_write_switches(world, capsys):
    world.monitor(capsys)
    call = json.loads((world.plan_file.parent / "plan.json.calls").read_text().splitlines()[0])
    assert call["argv"] == ["sync", "--photos", "--to", str(world.archive), "--format", "json"]
    assert call["env"]["PARRO_USERNAME"] == "parent@example.com"
    assert call["env"]["PARRO_PASSWORD_FILE"] == str(world.parro_dir / "password")
    assert call["env"]["PARRO_TOKEN_FILE"] == str(world.parro_dir / "tokens.json")
    assert not any(key.startswith("PARRO_ALLOW_") for key in call["env"])


def test_an_unknown_state_format_fails_instead_of_being_misread(world, capsys):
    world.plan(format=2)
    code, _, err = world.monitor(capsys)
    assert code == 1 and "format" in err


def test_parro_off_is_a_failure_with_a_clear_message(world, capsys):
    settings = json.loads((world.home / "settings.json").read_text())
    settings["parro"] = {"enabled": False}
    (world.home / "settings.json").write_text(json.dumps(settings))
    code, out, err = world.monitor(capsys)
    assert code == 1 and out == "" and "not enabled" in err

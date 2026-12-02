import importlib.util
import json
import sys
import types
from pathlib import Path

import pytest

ADDON = Path(__file__).resolve().parents[2] / "hermes_household"


class FakeCron:
    """The part of Hermes' cron.jobs that sync_jobs uses, with the same field handling for what it passes."""

    def __init__(self):
        self.jobs = []
        self.updates = []

    def list_jobs(self, include_disabled=False):
        return [dict(job) for job in self.jobs]

    def create_job(self, **fields):
        paused = fields.pop("paused", False)
        reason = fields.pop("paused_reason", None)
        self.created = getattr(self, "created", []) + [dict(fields)]
        self.jobs.append({
            "id": f"id{len(self.jobs)}", "schedule": self.parse_schedule(fields.pop("schedule")),
            "enabled": not paused, "paused_reason": reason if paused else None, **fields,
        })

    def pause_job(self, job_id, reason=None):
        next(job for job in self.jobs if job["id"] == job_id).update(enabled=False, paused_reason=reason)

    def resume_job(self, job_id):
        next(job for job in self.jobs if job["id"] == job_id).update(enabled=True, paused_reason=None)

    def update_job(self, job_id, updates):
        self.updates.append((job_id, updates))
        next(job for job in self.jobs if job["id"] == job_id).update(updates)

    def remove_job(self, job_id):
        self.jobs = [job for job in self.jobs if job["id"] != job_id]

    @staticmethod
    def parse_schedule(text):
        return {"kind": "interval", "text": text}


@pytest.fixture
def sync(tmp_path, monkeypatch):
    cron = FakeCron()
    package = types.ModuleType("cron")
    package.jobs = cron
    monkeypatch.setitem(sys.modules, "cron", package)
    monkeypatch.setitem(sys.modules, "cron.jobs", cron)
    spec = importlib.util.spec_from_file_location("sync_jobs_under_test", ADDON / "sync_jobs.py")
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    agent, household = tmp_path / "agent", tmp_path / "household"
    (agent / "cron").mkdir(parents=True)
    household.mkdir()
    monkeypatch.setattr(module, "AGENT_DIR", agent)
    monkeypatch.setattr(module, "HOUSEHOLD_DIR", household)

    def run(jobs, parro=False):
        (household / "settings.json").write_text(json.dumps({
            "notice_target": "telegram:1", "maintainer_target": "telegram:2", "timezone": "Europe/Amsterdam",
            "parro": {"enabled": parro},
        }), encoding="utf-8")
        (agent / "cron" / "jobs.json").write_text(json.dumps({"jobs": jobs}), encoding="utf-8")
        assert module.main() == 0

    module.run, module.cron = run, cron
    return module


def parro_job(**overrides):
    return {
        "name": "household-parro", "schedule": "every 15m", "monitor_script": "household_parro_monitor.py",
        "enabled_toolsets": ["mcp-parro"], "deliver": "@NOTICE@", "failure_deliver": "@MAINTAINER@", "prompt": "Process what changed.",
        **overrides,
    }


def test_a_monitor_job_is_created_with_its_monitor_script(sync):
    sync.run([parro_job()])
    (job,) = sync.cron.jobs
    assert job["monitor_script"] == "household_parro_monitor.py"
    assert job["deliver"] == "telegram:1" and job["failure_deliver"] == "telegram:2"


def test_a_changed_monitor_script_reaches_the_existing_job_and_an_unchanged_one_is_left_alone(sync):
    sync.run([parro_job()])
    sync.run([parro_job()])
    assert sync.cron.updates == []
    sync.run([parro_job(monitor_script="other_monitor.py")])
    assert sync.cron.updates == [("id0", {"monitor_script": "other_monitor.py"})]


def test_a_job_whose_feature_is_off_is_created_paused_and_never_sees_the_requires_key(sync):
    sync.run([parro_job(requires="parro"), {"name": "household-other", "schedule": "every 1h", "prompt": "x"}])
    parro, other = sync.cron.jobs
    assert not parro["enabled"] and parro["paused_reason"] == sync.FEATURE_OFF
    assert other["enabled"]
    assert all("requires" not in fields and "_on" not in fields for fields in sync.cron.created)


def test_turning_the_feature_on_resumes_the_job_and_turning_it_off_pauses_it_again(sync):
    sync.run([parro_job(requires="parro")])
    sync.run([parro_job(requires="parro")], parro=True)
    assert sync.cron.jobs[0]["enabled"]
    sync.run([parro_job(requires="parro")], parro=False)
    assert not sync.cron.jobs[0]["enabled"] and sync.cron.jobs[0]["paused_reason"] == sync.FEATURE_OFF


def test_a_pause_made_by_hand_survives_the_feature_being_on(sync):
    sync.run([parro_job(requires="parro")], parro=True)
    sync.cron.pause_job("id0", "paused by the family")
    sync.run([parro_job(requires="parro")], parro=True)
    assert not sync.cron.jobs[0]["enabled"] and sync.cron.jobs[0]["paused_reason"] == "paused by the family"

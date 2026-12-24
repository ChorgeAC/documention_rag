"""Unit tests for the on-demand ingest launcher. No AWS: the ECS client is faked."""
import pytest

from app import ingest_launcher as L


@pytest.fixture
def configured(monkeypatch):
    s = L.settings
    monkeypatch.setattr(s, "ingest_run_cluster", "atlas")
    monkeypatch.setattr(s, "ingest_run_taskdef", "atlas-worker")
    monkeypatch.setattr(s, "ingest_run_container", "worker")
    monkeypatch.setattr(s, "ingest_run_subnets", "subnet-a, subnet-b")
    monkeypatch.setattr(s, "ingest_run_security_groups", "sg-1")
    monkeypatch.setattr(s, "ingest_run_public_ip", True)


class FakeEcs:
    def __init__(self, resp=None, boom=False):
        self.calls, self.resp, self.boom = [], resp or {"failures": []}, boom

    def run_task(self, **kw):
        if self.boom:
            raise RuntimeError("ecs down")
        self.calls.append(kw)
        return self.resp


def test_disabled_when_not_configured(monkeypatch):
    monkeypatch.setattr(L.settings, "ingest_run_cluster", "")
    assert L.enabled() is False
    assert L.launch("d1") is False


def test_launch_builds_the_right_task(configured, monkeypatch):
    ecs = FakeEcs()
    monkeypatch.setattr(L, "_ecs", lambda: ecs)
    assert L.launch("d1") is True
    kw = ecs.calls[0]
    assert kw["cluster"] == "atlas" and kw["taskDefinition"] == "atlas-worker" and kw["launchType"] == "FARGATE"
    net = kw["networkConfiguration"]["awsvpcConfiguration"]
    assert net["subnets"] == ["subnet-a", "subnet-b"] and net["securityGroups"] == ["sg-1"]
    assert net["assignPublicIp"] == "ENABLED"
    override = kw["overrides"]["containerOverrides"][0]
    assert override["name"] == "worker"
    assert override["command"] == ["python", "-m", "worker.ingest", "--doc", "d1", "--only-uploaded"]


def test_ecs_failures_are_reported_not_raised(configured, monkeypatch):
    monkeypatch.setattr(L, "_ecs", lambda: FakeEcs(resp={"failures": [{"reason": "capacity"}]}))
    assert L.launch("d1") is False


def test_launch_never_raises(configured, monkeypatch):
    monkeypatch.setattr(L, "_ecs", lambda: FakeEcs(boom=True))
    assert L.launch("d1") is False

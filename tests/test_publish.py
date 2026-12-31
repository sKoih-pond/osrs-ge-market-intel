"""The hourly deploy (ADR-0021): upload a Worker version, then deploy that version at 100%.
Never `wrangler deploy`, which also writes routes and so needs a zone permission. A deploy that
fails after a good upload is tried again with the same version, inside a fixed time limit."""

import json
import subprocess
from datetime import UTC, datetime, timedelta
from pathlib import Path

import pytest

from ge_intel import publish

VERSION = "0b6a2f1c-1d2e-4f3a-9b8c-7d6e5f4a3b2c"
CONFIG = ["--config", str(publish.SITE / "wrangler.jsonc")]
DEPLOY = ["npx", "--no-install", "wrangler", "versions", "deploy", f"{VERSION}@100", "--yes"]
DEPLOY += CONFIG
T0 = datetime(2026, 12, 29, 22, 12, 30, tzinfo=UTC)  # about when the 22:06 run's deploy failed


class FakeClock:
    """Wall-clock time that moves only when the code sleeps or a command times out."""

    def __init__(self):
        self.now, self.slept = T0, []

    def __call__(self):
        return self.now

    def sleep(self, seconds):
        self.slept.append(seconds)
        self.now += timedelta(seconds=seconds)


class FakeWrangler:
    """Records each command; an upload writes Wrangler's output file as 4.150.0 does. `deploys`
    says what each `versions deploy` does in turn, "ok" once the list runs out: "fail" exits 1,
    and "timeout" moves the clock on by the command's timeout, then raises as subprocess.run
    does."""

    def __init__(self, version_id=VERSION):
        self.version_id, self.calls = version_id, []
        self.clock, self.deploys, self.timeouts, self.raised = FakeClock(), [], [], []

    def __call__(self, argv, *, cwd, env, check, timeout):
        self.calls.append(argv)
        if argv[3:5] == ["versions", "upload"]:
            entries = [
                {"type": "wrangler-session", "version": 1},
                {"type": "version-upload", "version": 1, "version_id": self.version_id},
            ]
            Path(env["WRANGLER_OUTPUT_FILE_PATH"]).write_text(
                "".join(json.dumps(e) + "\n" for e in entries)
            )
            return
        self.timeouts.append(timeout)
        outcome = self.deploys.pop(0) if self.deploys else "ok"
        if outcome == "fail":
            self.raised.append(subprocess.CalledProcessError(1, argv))
        elif outcome == "timeout":
            self.clock.now += timedelta(seconds=timeout)
            self.raised.append(subprocess.TimeoutExpired(argv, timeout))
        else:
            return
        raise self.raised[-1]


@pytest.fixture
def wrangler(monkeypatch):
    monkeypatch.setenv("CLOUDFLARE_API_TOKEN", "test-token")
    monkeypatch.setenv("CLOUDFLARE_ACCOUNT_ID", "test-account")
    fake = FakeWrangler()
    monkeypatch.setattr(publish.subprocess, "run", fake)
    return fake


def deploy(wrangler, dist, deadline=None):
    """`publish.deploy` on the fake's clock, so no test waits."""
    publish.deploy(dist, deadline, clock=wrangler.clock, sleep=wrangler.clock.sleep)


def attempts(capsys) -> list[dict]:
    lines = map(json.loads, capsys.readouterr().out.splitlines())
    return [e for e in lines if e["event"] == "deploy_attempt"]


def test_deploy_uploads_a_version_then_sends_it_all_traffic(wrangler, tmp_path):
    publish.deploy(tmp_path)
    npx = ["npx", "--no-install", "wrangler"]
    assert wrangler.calls == [
        [*npx, "versions", "upload", *CONFIG],
        [*npx, "versions", "deploy", f"{VERSION}@100", "--yes", *CONFIG],
    ]


def test_an_upload_without_a_version_id_deploys_nothing(wrangler, tmp_path):
    wrangler.version_id = None  # Wrangler abandoned the upload but exited 0
    with pytest.raises(RuntimeError, match="no version id"):
        publish.deploy(tmp_path)
    assert [c[4] for c in wrangler.calls] == ["upload"]


def test_deploy_needs_the_token_and_account(wrangler, monkeypatch, tmp_path):
    monkeypatch.delenv("CLOUDFLARE_API_TOKEN")
    with pytest.raises(RuntimeError, match="CLOUDFLARE_API_TOKEN"):
        publish.deploy(tmp_path)
    assert wrangler.calls == []


def test_a_deploy_that_works_logs_one_attempt(wrangler, tmp_path, capsys):
    deploy(wrangler, tmp_path)
    assert attempts(capsys) == [
        {"event": "deploy_attempt", "attempt": 1, "version_id": VERSION, "seconds": 0.0, "ok": True}
    ]
    assert wrangler.timeouts == [60] and wrangler.clock.slept == []


def test_a_failed_deploy_is_tried_again_with_the_same_version(wrangler, tmp_path, capsys):
    wrangler.deploys = ["fail", "ok"]
    deploy(wrangler, tmp_path)
    assert [c[4] for c in wrangler.calls] == ["upload", "deploy", "deploy"]  # no second upload
    assert wrangler.calls[1:] == [DEPLOY, DEPLOY] and wrangler.clock.slept == [10]
    first, second = attempts(capsys)
    assert (first["attempt"], first["ok"], second["attempt"], second["ok"]) == (1, False, 2, True)
    assert first["version_id"] == second["version_id"] == VERSION
    assert first["error"] == repr(wrangler.raised[0]) and "error" not in second


def test_a_deploy_that_keeps_failing_raises_its_first_error_inside_the_limit(wrangler, tmp_path):
    wrangler.deploys = ["fail", "fail", "fail"]
    with pytest.raises(subprocess.CalledProcessError) as raised:
        deploy(wrangler, tmp_path)
    assert raised.value is wrangler.raised[0]
    assert wrangler.calls.count(DEPLOY) == 3 and wrangler.clock.slept == [10, 30]
    assert wrangler.clock.now - T0 <= timedelta(seconds=120)


def test_deploys_that_time_out_stop_at_the_limit(wrangler, tmp_path, capsys):
    wrangler.deploys = ["timeout", "timeout", "timeout"]
    with pytest.raises(subprocess.TimeoutExpired) as raised:
        deploy(wrangler, tmp_path)
    assert raised.value is wrangler.raised[0]
    # The first try keeps its own 60 s, as before; after it, 10 + 60 + 30 + 20 s fill the limit.
    assert wrangler.timeouts == [60, 60, 20]
    first_failure = T0 + timedelta(seconds=60)
    assert wrangler.clock.now - first_failure == publish.DEPLOY_RETRY_LIMIT
    assert publish.DEPLOY_RETRY_LIMIT == timedelta(seconds=120)
    assert [e["ok"] for e in attempts(capsys)] == [False, False, False]


def test_a_retry_never_runs_past_the_run_budget(wrangler, tmp_path):
    wrangler.deploys = ["fail", "timeout"]
    budget_ends = T0 + timedelta(seconds=60)
    with pytest.raises(subprocess.CalledProcessError) as raised:
        deploy(wrangler, tmp_path, budget_ends)
    assert raised.value is wrangler.raised[0]
    assert wrangler.timeouts == [60, 50] and wrangler.clock.slept == [10]
    assert wrangler.clock.now == budget_ends


def test_no_retry_once_too_little_of_the_run_budget_is_left(wrangler, tmp_path):
    wrangler.deploys = ["fail"]
    with pytest.raises(subprocess.CalledProcessError) as raised:
        deploy(wrangler, tmp_path, T0 + timedelta(seconds=20))  # 10 s wait leaves under 15 s
    assert raised.value is wrangler.raised[0]
    assert wrangler.calls.count(DEPLOY) == 1 and wrangler.clock.slept == []

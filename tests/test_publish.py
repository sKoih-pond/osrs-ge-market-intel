"""The hourly deploy (ADR-0021): upload a Worker version, then deploy that version at 100%.
Never `wrangler deploy`, which also writes routes and so needs a zone permission."""

import json
from pathlib import Path

import pytest

from ge_intel import publish

VERSION = "0b6a2f1c-1d2e-4f3a-9b8c-7d6e5f4a3b2c"
CONFIG = ["--config", str(publish.SITE / "wrangler.jsonc")]


class FakeWrangler:
    """Records each command; an upload writes Wrangler's output file as 4.150.0 does."""

    def __init__(self, version_id=VERSION):
        self.version_id, self.calls = version_id, []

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


@pytest.fixture
def wrangler(monkeypatch):
    monkeypatch.setenv("CLOUDFLARE_API_TOKEN", "test-token")
    monkeypatch.setenv("CLOUDFLARE_ACCOUNT_ID", "test-account")
    fake = FakeWrangler()
    monkeypatch.setattr(publish.subprocess, "run", fake)
    return fake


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

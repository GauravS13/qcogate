from __future__ import annotations

import dataclasses
import re
import shutil
from datetime import date
from pathlib import Path

import pytest

import qcogate.config as _config
from qcogate.app import build_app
from qcogate.config import REPO_ROOT, load_settings
from qcogate.llm import LLMResult, Usage
from qcogate.models import DocumentExtraction

# Hermetic tests: load_settings() would read the developer's repo-root .env (for example the walk-away demo's short
# follow-up timers, which break the follow-up tests) and copy it into os.environ. The suite never relies on .env, so
# the loader is a no-op here; the real one stays available through the `real_load_dotenv` fixture for its own test.
_REAL_LOAD_DOTENV = _config._load_dotenv
_config._load_dotenv = lambda path: None


@pytest.fixture
def real_load_dotenv():
    return _REAL_LOAD_DOTENV


class FakeLLM:
    """Deterministic stand-in for the LLM. It returns the scenario's ground-truth extraction for each filename,
    so tests exercise every deterministic part of the pipeline (grounding, rules, policy, actions, audit)."""

    def __init__(self, truth: dict[str, dict], delay: float = 0.0):
        self.truth = truth
        self.delay = delay
        self.calls = 0

    async def complete_json(self, *, system, user, schema, usage: Usage, max_calls, max_cost, on_event=None):
        import asyncio
        if self.delay:
            await asyncio.sleep(self.delay)
        self.calls += 1
        usage.calls += 1
        fn = re.search(r'<document filename="([^"]+)">', user).group(1)
        data = self.truth.get(fn) or {"doc_type": "OTHER"}
        return LLMResult(DocumentExtraction.model_validate(data), False, f"fake-{fn}", usage)

    async def aclose(self):
        pass


@pytest.fixture
def settings(tmp_path: Path):
    reg = tmp_path / "regulatory_data"
    shutil.copytree(REPO_ROOT / "regulatory_data" / "qcos", reg / "qcos")
    shutil.copytree(REPO_ROOT / "regulatory_data" / "licensees", reg / "licensees")
    s = load_settings()
    return dataclasses.replace(
        s, data_dir=tmp_path / "data", db_path=tmp_path / "data" / "t.sqlite3", regulatory_dir=reg,
        traces_dir=tmp_path / "traces", inbox_folder=tmp_path / "inbox", outbox_folder=tmp_path / "outbox",
        mail_transport="folder", inbox_mode="folder", llm_record_dir=tmp_path / "llm", admin_token="test-admin")


@pytest.fixture
def make_app(settings):
    apps = []

    def _make(truth: dict[str, dict], delay: float = 0.0):
        app = build_app(settings, llm=FakeLLM(truth, delay))
        app.investigator.as_of_override = date(2026, 11, 28)
        apps.append(app)
        return app

    yield _make
    for a in apps:
        a.db.close()

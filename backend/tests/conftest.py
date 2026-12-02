"""Test configuration.

Unit tests need nothing external. API/worker tests use PostgreSQL when TEST_DATABASE_URL is set and
fall back to SQLite otherwise; Neo4j/Qdrant/Redis tests run only when TEST_NEO4J_URI / TEST_QDRANT_URL /
TEST_REDIS_URL are provided.
"""
import os
import sys
import tempfile
from pathlib import Path

BACKEND = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(BACKEND))

_tmp = tempfile.mkdtemp(prefix="aegis-tests-")
os.environ["DATABASE_URL"] = os.environ.get("TEST_DATABASE_URL") or f"sqlite+aiosqlite:///{_tmp}/aegis.db"
os.environ["SECRET_KEY"] = "test-secret-key-that-is-long-enough-0123456789"
os.environ["ALLOWED_HOSTS"] = "testserver,localhost"
os.environ["FRONTEND_ORIGIN"] = "http://localhost:3000"
os.environ["EMBEDDED_WORKER"] = "false"
os.environ["REPOS_STORAGE_PATH"] = os.path.join(_tmp, "storage")
os.environ["GEMINI_API_KEY"] = ""
os.environ["REDIS_URL"] = os.environ.get("TEST_REDIS_URL", "")
os.environ["NEO4J_URI"] = os.environ.get("TEST_NEO4J_URI", "")
os.environ["NEO4J_USER"] = os.environ.get("TEST_NEO4J_USER", "neo4j")
os.environ["NEO4J_PASSWORD"] = os.environ.get("TEST_NEO4J_PASSWORD", "")
os.environ["QDRANT_URL"] = os.environ.get("TEST_QDRANT_URL", "")

import pytest  # noqa: E402

FIXTURE_REPO = Path(__file__).parent / "fixtures" / "sample_repo"


@pytest.fixture(scope="session")
def fixture_repo() -> Path:
    return FIXTURE_REPO


class FakeLLM:
    """Returns queued responses in order; records the prompts it received."""

    def __init__(self, *responses: str):
        self.responses = list(responses)
        self.calls = []

    async def ainvoke(self, messages):
        self.calls.append(messages)
        text = self.responses.pop(0) if self.responses else "[]"
        return type("Resp", (), {"content": text})()


@pytest.fixture
def fake_llm():
    return FakeLLM

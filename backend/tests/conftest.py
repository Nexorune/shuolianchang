import os
import tempfile
from collections.abc import Generator
from pathlib import Path


TEST_ROOT = Path(tempfile.mkdtemp(prefix="expression-coach-tests-"))
os.environ["APP_ENV"] = "test"
os.environ["DATABASE_URL"] = f"sqlite:///{TEST_ROOT / 'test.db'}"
os.environ["DATA_DIR"] = str(TEST_ROOT / "data")
os.environ["ANALYSIS_PROVIDER"] = "disabled"

import pytest  # noqa: E402
from fastapi.testclient import TestClient  # noqa: E402

from app.core.database import Base, engine  # noqa: E402
from app.main import app  # noqa: E402


@pytest.fixture(autouse=True)
def clean_database() -> Generator[None, None, None]:
    Base.metadata.drop_all(bind=engine)
    Base.metadata.create_all(bind=engine)
    recordings_dir = TEST_ROOT / "data" / "recordings"
    recordings_dir.mkdir(parents=True, exist_ok=True)
    for file in recordings_dir.iterdir():
        file.unlink()
    yield


@pytest.fixture
def client() -> Generator[TestClient, None, None]:
    with TestClient(app) as test_client:
        yield test_client


@pytest.fixture
def client_id() -> str:
    return "11111111-1111-4111-8111-111111111111"


@pytest.fixture
def headers(client_id: str) -> dict[str, str]:
    return {"X-Client-Id": client_id}


@pytest.fixture
def practice_payload() -> dict[str, object]:
    return {
        "scenario_type": "work_report",
        "title": "汇报项目进展",
        "audience": "直属领导",
        "goal": "说明当前风险并争取支持",
        "target_duration_seconds": 180,
        "required_points": ["当前进度", "风险", "下一步"],
        "assist_mode": "both",
    }


@pytest.fixture
def webm_bytes() -> bytes:
    return b"\x1aE\xdf\xa3" + b"\x00" * 32

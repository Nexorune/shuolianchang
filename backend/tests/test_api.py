from pathlib import Path
from uuid import uuid4

from fastapi.testclient import TestClient

from app.core.config import get_settings
from app.core.database import SessionLocal
from app.models import AnalysisJob, Feedback


def create_practice(client: TestClient, headers: dict[str, str], payload: dict[str, object]) -> dict[str, object]:
    response = client.post("/api/v1/practices", headers=headers, json=payload)
    assert response.status_code == 201
    return response.json()


def test_health_reports_provider_unavailable(client: TestClient) -> None:
    response = client.get("/api/v1/health")
    assert response.status_code == 200
    assert response.json() == {
        "status": "ok",
        "database": "ok",
        "analysis_provider": "disabled",
        "provider_ready": False,
    }


def test_localhost_and_loopback_origins_are_allowed(client: TestClient) -> None:
    for origin in ("http://localhost:3000", "http://127.0.0.1:3000"):
        response = client.options(
            "/api/v1/practices",
            headers={
                "Origin": origin,
                "Access-Control-Request-Method": "POST",
                "Access-Control-Request-Headers": "content-type,x-client-id",
            },
        )
        assert response.status_code == 200
        assert response.headers["access-control-allow-origin"] == origin


def test_create_read_and_ownership(
    client: TestClient, headers: dict[str, str], practice_payload: dict[str, object]
) -> None:
    practice = create_practice(client, headers, practice_payload)
    response = client.get(f"/api/v1/practices/{practice['id']}", headers=headers)
    assert response.status_code == 200
    assert response.json()["title"] == "汇报项目进展"

    other_headers = {"X-Client-Id": str(uuid4())}
    hidden = client.get(f"/api/v1/practices/{practice['id']}", headers=other_headers)
    assert hidden.status_code == 404
    assert hidden.json()["error"]["code"] == "PRACTICE_NOT_FOUND"


def test_validation_error_is_stable(client: TestClient, headers: dict[str, str]) -> None:
    response = client.post(
        "/api/v1/practices",
        headers=headers,
        json={"scenario_type": "work_report", "title": "", "target_duration_seconds": 9999},
    )
    assert response.status_code == 422
    assert response.json() == {
        "error": {"code": "VALIDATION_ERROR", "message": "输入内容不符合要求，请检查后重试。"}
    }


def test_assist_is_limited_and_persisted(
    client: TestClient, headers: dict[str, str], practice_payload: dict[str, object]
) -> None:
    practice = create_practice(client, headers, practice_payload)
    response = client.post(
        f"/api/v1/practices/{practice['id']}/assist",
        headers=headers,
        json={"elapsed_seconds": 80},
    )
    assert response.status_code == 201
    data = response.json()
    assert data["structure_question"]
    assert 1 <= len(data["keywords"]) <= 3
    assert all(len(item) <= 12 for item in data["keywords"])
    assert data["example_sentence"]
    assert "[" in data["example_sentence"]


def test_upload_rejects_mismatched_file_type(
    client: TestClient, headers: dict[str, str], practice_payload: dict[str, object]
) -> None:
    practice = create_practice(client, headers, practice_payload)
    response = client.post(
        f"/api/v1/practices/{practice['id']}/recordings",
        headers=headers,
        files={"file": ("recording.webm", b"not-a-webm-file", "audio/webm")},
        data={"duration_seconds": "12", "retain_audio": "true", "metrics_json": "{}"},
    )
    assert response.status_code == 415
    assert response.json()["error"]["code"] == "AUDIO_TYPE_MISMATCH"


def test_retained_audio_can_be_replayed_only_by_its_owner(
    client: TestClient,
    headers: dict[str, str],
    practice_payload: dict[str, object],
    webm_bytes: bytes,
) -> None:
    practice = create_practice(client, headers, practice_payload)
    recording = client.post(
        f"/api/v1/practices/{practice['id']}/recordings",
        headers=headers,
        files={"file": ("recording.webm", webm_bytes, "audio/webm")},
        data={"duration_seconds": "12", "retain_audio": "true", "metrics_json": "{}"},
    ).json()

    replay = client.get(f"/api/v1/recordings/{recording['id']}/audio", headers=headers)
    assert replay.status_code == 200
    assert replay.content == webm_bytes
    assert replay.headers["content-type"].startswith("audio/webm")
    assert replay.headers["cache-control"] == "private, no-store"

    stranger = client.get(
        f"/api/v1/recordings/{recording['id']}/audio",
        headers={"X-Client-Id": str(uuid4())},
    )
    assert stranger.status_code == 404
    assert stranger.json()["error"]["code"] == "RECORDING_NOT_FOUND"


def test_non_retained_audio_is_not_available_after_analysis(
    client: TestClient,
    headers: dict[str, str],
    practice_payload: dict[str, object],
    webm_bytes: bytes,
) -> None:
    practice = create_practice(client, headers, practice_payload)
    recording = client.post(
        f"/api/v1/practices/{practice['id']}/recordings",
        headers=headers,
        files={"file": ("recording.webm", webm_bytes, "audio/webm")},
        data={"duration_seconds": "12", "retain_audio": "false", "metrics_json": "{}"},
    ).json()
    client.post(f"/api/v1/recordings/{recording['id']}/analysis-jobs", headers=headers)

    replay = client.get(f"/api/v1/recordings/{recording['id']}/audio", headers=headers)
    assert replay.status_code == 404
    assert replay.json()["error"]["code"] == "AUDIO_NOT_RETAINED"


def test_failed_analysis_purges_non_retained_audio_and_allows_reupload(
    client: TestClient,
    headers: dict[str, str],
    practice_payload: dict[str, object],
    webm_bytes: bytes,
) -> None:
    practice = create_practice(client, headers, practice_payload)
    upload = client.post(
        f"/api/v1/practices/{practice['id']}/recordings",
        headers=headers,
        files={"file": ("recording.webm", webm_bytes, "audio/webm")},
        data={
            "duration_seconds": "12",
            "retain_audio": "false",
            "metrics_json": '{"volumeFrames":[0.1,0.2]}',
        },
    )
    assert upload.status_code == 201
    recording = upload.json()
    job_response = client.post(
        f"/api/v1/recordings/{recording['id']}/analysis-jobs",
        headers=headers,
    )
    assert job_response.status_code == 202
    job_id = job_response.json()["id"]

    job = client.get(f"/api/v1/analysis-jobs/{job_id}", headers=headers).json()
    assert job["status"] == "failed"
    assert job["error_code"] == "PROVIDER_NOT_CONFIGURED"
    assert "真实" in job["error_message"]
    recordings_dir = get_settings().data_dir / "recordings"
    assert list(recordings_dir.iterdir()) == []

    retry = client.post(
        f"/api/v1/practices/{practice['id']}/recordings",
        headers=headers,
        files={"file": ("recording.webm", webm_bytes, "audio/webm")},
        data={
            "duration_seconds": "12",
            "retain_audio": "false",
            "metrics_json": '{"volumeFrames":[0.1,0.2]}',
        },
    )
    assert retry.status_code == 201
    assert retry.json()["id"] != recording["id"]


def test_analysis_submission_reuses_completed_job(
    client: TestClient,
    headers: dict[str, str],
    practice_payload: dict[str, object],
    webm_bytes: bytes,
) -> None:
    practice = create_practice(client, headers, practice_payload)
    recording = client.post(
        f"/api/v1/practices/{practice['id']}/recordings",
        headers=headers,
        files={"file": ("recording.webm", webm_bytes, "audio/webm")},
        data={"duration_seconds": "12", "retain_audio": "true", "metrics_json": "{}"},
    ).json()
    with SessionLocal() as session:
        completed = AnalysisJob(
            recording_id=recording["id"],
            provider="aihubmix",
            status="completed",
        )
        session.add(completed)
        session.flush()
        feedback = Feedback(
            analysis_job_id=completed.id,
            transcript=[],
            content={},
            provider="aihubmix",
            model="test-model",
            prompt_version="feedback_v2",
        )
        session.add(feedback)
        session.commit()
        completed_id = completed.id
        feedback_id = feedback.id

    response = client.post(
        f"/api/v1/recordings/{recording['id']}/analysis-jobs",
        headers=headers,
    )
    assert response.status_code == 202
    assert response.json()["id"] == completed_id
    assert response.json()["feedback_id"] == feedback_id


def test_latest_report_can_be_reopened_only_by_its_device(
    client: TestClient,
    headers: dict[str, str],
    practice_payload: dict[str, object],
    webm_bytes: bytes,
) -> None:
    missing = client.get("/api/v1/feedback/latest", headers=headers)
    assert missing.status_code == 404

    practice = create_practice(client, headers, practice_payload)
    recording = client.post(
        f"/api/v1/practices/{practice['id']}/recordings",
        headers=headers,
        files={"file": ("recording.webm", webm_bytes, "audio/webm")},
        data={"duration_seconds": "12", "retain_audio": "true", "metrics_json": "{}"},
    ).json()
    with SessionLocal() as session:
        completed = AnalysisJob(recording_id=recording["id"], provider="aihubmix", status="completed")
        session.add(completed)
        session.flush()
        feedback = Feedback(
            analysis_job_id=completed.id,
            transcript=[],
            content={},
            provider="aihubmix",
            model="test-model",
            prompt_version="feedback_v2",
        )
        session.add(feedback)
        session.commit()
        feedback_id = feedback.id

    response = client.get("/api/v1/feedback/latest", headers=headers)
    assert response.status_code == 200
    assert response.json()["feedback_id"] == feedback_id
    assert response.json()["practice_id"] == practice["id"]
    assert response.json()["duration_seconds"] == 12

    other_headers = {"X-Client-Id": str(uuid4())}
    hidden = client.get("/api/v1/feedback/latest", headers=other_headers)
    assert hidden.status_code == 404


def test_delete_requires_confirmation_and_removes_audio(
    client: TestClient,
    headers: dict[str, str],
    practice_payload: dict[str, object],
    webm_bytes: bytes,
) -> None:
    practice = create_practice(client, headers, practice_payload)
    upload = client.post(
        f"/api/v1/practices/{practice['id']}/recordings",
        headers=headers,
        files={"file": ("recording.webm", webm_bytes, "audio/webm")},
        data={"duration_seconds": "12", "retain_audio": "true", "metrics_json": "{}"},
    )
    assert upload.status_code == 201
    recordings_dir = get_settings().data_dir / "recordings"
    assert len(list(recordings_dir.iterdir())) == 1

    refused = client.delete(f"/api/v1/practices/{practice['id']}", headers=headers)
    assert refused.status_code == 409
    deleted = client.delete(f"/api/v1/practices/{practice['id']}?confirm=true", headers=headers)
    assert deleted.status_code == 204
    assert list(recordings_dir.iterdir()) == []


def test_missing_client_id_uses_unified_error(client: TestClient, practice_payload: dict[str, object]) -> None:
    response = client.post("/api/v1/practices", json=practice_payload)
    assert response.status_code == 401
    assert response.json()["error"] == {"code": "CLIENT_ID_REQUIRED", "message": "缺少本机身份标识。"}

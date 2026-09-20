import asyncio
from pathlib import Path

from sqlalchemy import select

from app.core.config import Settings, get_settings
from app.core.database import SessionLocal
from app.models import AnalysisJob, Practice, Recording
from app.schemas.domain import (
    DimensionScore,
    Evidence,
    FeedbackItem,
    FeedbackPayload,
    TranscriptSegment,
)
from app.services.analysis import recover_interrupted_jobs, run_analysis_job
from app.services.providers.base import AnalysisProvider, ProviderResult


class FakeProvider(AnalysisProvider):
    name = "fake-test-only"
    ready = True

    async def analyze(self, audio_path: Path, context: dict[str, object]) -> ProviderResult:
        assert audio_path.exists()
        assert context["scenario_type"] == "self_intro"
        return ProviderResult(
            transcript=[TranscriptSegment(start_seconds=0, end_seconds=2, text="大家好，我是小林。", confidence=0.99)],
            feedback=FeedbackPayload(
                summary="用户完成了简短自我介绍。",
                completion={"duration_seconds": 2},
                strengths=[
                    FeedbackItem(
                        title="开场直接",
                        detail="开头直接说明身份。",
                        evidence=Evidence(start_seconds=0, quote="大家好，我是小林。"),
                    )
                ],
                improvements=[
                    FeedbackItem(
                        title="补充目标",
                        detail="还没有说明本次介绍的目的。",
                        action="下一遍在身份后补一句与场景相关的目标。",
                        evidence=Evidence(start_seconds=0, quote="大家好，我是小林。"),
                    )
                ],
                next_practice="用 30 秒完成身份、相关经历和目标三部分。",
                dimensions=[DimensionScore(dimension="结构", level=3, confidence=0.8, note="已有开场，内容仍较短。")],
            ),
            provider=self.name,
            model="fake-model",
        )


def seed_job() -> str:
    settings = get_settings()
    recordings_dir = settings.data_dir / "recordings"
    recordings_dir.mkdir(parents=True, exist_ok=True)
    path = recordings_dir / "seed.webm"
    path.write_bytes(b"\x1aE\xdf\xa3" + b"\x00" * 32)
    with SessionLocal() as session:
        practice = Practice(
            owner_id="11111111-1111-4111-8111-111111111111",
            scenario_type="self_intro",
            title="自我介绍",
            audience="同事",
            goal="让大家认识我",
            target_duration_seconds=60,
            required_points=[],
            assist_mode="both",
        )
        session.add(practice)
        session.flush()
        recording = Recording(
            practice_id=practice.id,
            relative_path="seed.webm",
            mime_type="audio/webm",
            size_bytes=36,
            duration_seconds=2,
            metrics={},
            retain_audio=True,
        )
        session.add(recording)
        session.flush()
        job = AnalysisJob(recording_id=recording.id, provider="fake-test-only", status="queued")
        session.add(job)
        session.commit()
        return job.id


def test_successful_provider_result_is_validated_and_persisted() -> None:
    job_id = seed_job()
    asyncio.run(run_analysis_job(job_id, get_settings(), provider_factory=lambda _settings: FakeProvider()))
    with SessionLocal() as session:
        job = session.scalar(select(AnalysisJob).where(AnalysisJob.id == job_id))
        assert job is not None
        assert job.status == "completed"
        assert job.feedback is not None
        assert job.feedback.content["improvements"][0]["action"]


def test_interrupted_job_is_recovered_as_failed() -> None:
    job_id = seed_job()
    with SessionLocal() as session:
        job = session.get(AnalysisJob, job_id)
        assert job is not None
        job.status = "processing"
        session.commit()
        assert recover_interrupted_jobs(session) == 1
        session.refresh(job)
        assert job.status == "failed"
        assert job.error_code == "PROCESS_INTERRUPTED"

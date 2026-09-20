from datetime import datetime, timezone
from pathlib import Path
from typing import Callable

from sqlalchemy import select, update
from sqlalchemy.orm import Session, selectinload

from app.core.config import Settings
from app.core.database import SessionLocal
from app.models import AnalysisJob, Feedback, Recording
from app.services.providers.base import AnalysisProvider, ProviderError
from app.services.providers.disabled import DisabledAnalysisProvider
from app.services.providers.local_mlx import LocalMlxAnalysisProvider
from app.services.storage import delete_recording


def utc_now() -> datetime:
    return datetime.now(timezone.utc)


def get_provider(settings: Settings) -> AnalysisProvider:
    if settings.analysis_provider == "disabled":
        return DisabledAnalysisProvider()
    if settings.analysis_provider == "local_mlx":
        return LocalMlxAnalysisProvider(settings)
    return DisabledAnalysisProvider()


def recover_interrupted_jobs(session: Session) -> int:
    result = session.execute(
        update(AnalysisJob)
        .where(AnalysisJob.status == "processing")
        .values(
            status="failed",
            error_code="PROCESS_INTERRUPTED",
            error_message="上次分析因服务重启中断，请重新提交。",
            completed_at=utc_now(),
        )
    )
    session.commit()
    return int(result.rowcount or 0)


async def run_analysis_job(
    job_id: str,
    settings: Settings,
    provider_factory: Callable[[Settings], AnalysisProvider] = get_provider,
) -> None:
    with SessionLocal() as session:
        job = session.scalar(
            select(AnalysisJob)
            .options(selectinload(AnalysisJob.recording).selectinload(Recording.practice))
            .where(AnalysisJob.id == job_id)
        )
        if job is None or job.status != "queued":
            return
        job.status = "processing"
        job.started_at = utc_now()
        job.recording.status = "processing"
        session.commit()

        try:
            provider = provider_factory(settings)
            if not job.recording.relative_path:
                raise ProviderError("AUDIO_MISSING", "录音文件不存在，无法分析。")
            audio_path = (settings.data_dir / "recordings" / job.recording.relative_path).resolve()
            recordings_dir = (settings.data_dir / "recordings").resolve()
            if audio_path.parent != recordings_dir or not audio_path.exists():
                raise ProviderError("AUDIO_MISSING", "录音文件不存在，无法分析。")
            practice = job.recording.practice
            result = await provider.analyze(
                audio_path,
                {
                    "scenario_type": practice.scenario_type,
                    "title": practice.title,
                    "audience": practice.audience,
                    "goal": practice.goal,
                    "target_duration_seconds": practice.target_duration_seconds,
                    "required_points": practice.required_points,
                    "recording_duration_seconds": job.recording.duration_seconds,
                    "metrics": job.recording.metrics,
                },
            )
            feedback = Feedback(
                analysis_job_id=job.id,
                transcript=[segment.model_dump() for segment in result.transcript],
                content=result.feedback.model_dump(),
                provider=result.provider,
                model=result.model,
                prompt_version=result.prompt_version,
            )
            session.add(feedback)
            job.provider = result.provider
            job.status = "completed"
            job.completed_at = utc_now()
            job.recording.status = "ready"
        except ProviderError as exc:
            job.status = "failed"
            job.error_code = exc.code
            job.error_message = exc.message
            job.completed_at = utc_now()
            job.recording.status = "failed"
        except Exception:
            job.status = "failed"
            job.error_code = "ANALYSIS_FAILED"
            job.error_message = "分析未能完成，请稍后重试。"
            job.completed_at = utc_now()
            job.recording.status = "failed"
        finally:
            if not job.recording.retain_audio:
                delete_recording(settings.data_dir, job.recording.relative_path)
                job.recording.relative_path = None
                job.recording.status = "purged" if job.status in {"completed", "failed"} else job.recording.status
            session.commit()

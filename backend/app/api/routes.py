import json
from pathlib import Path

from fastapi import APIRouter, BackgroundTasks, Depends, File, Form, Query, UploadFile
from fastapi.responses import FileResponse
from sqlalchemy import select, text
from sqlalchemy.orm import Session, selectinload

from app.core.auth import require_client_id
from app.core.config import Settings, get_settings
from app.core.database import get_db
from app.core.errors import AppError
from app.models import AnalysisJob, AssistEvent, Feedback, Practice, Recording
from app.schemas.domain import (
    AnalysisJobResponse,
    AssistRequest,
    AssistResponse,
    FeedbackPayload,
    FeedbackResponse,
    HealthResponse,
    LatestReportResponse,
    PracticeCreate,
    PracticeResponse,
    RecordingResponse,
    TranscriptSegment,
)
from app.services.analysis import get_provider, run_analysis_job
from app.services.storage import delete_recording, parse_metrics, save_upload
from app.services.templates import build_assist


router = APIRouter(prefix="/api/v1")


def owned_practice(session: Session, practice_id: str, owner_id: str) -> Practice:
    practice = session.scalar(select(Practice).where(Practice.id == practice_id, Practice.owner_id == owner_id))
    if practice is None:
        raise AppError("PRACTICE_NOT_FOUND", "练习不存在或不属于当前设备。", 404)
    return practice


def owned_recording(session: Session, recording_id: str, owner_id: str) -> Recording:
    recording = session.scalar(
        select(Recording)
        .join(Recording.practice)
        .where(Recording.id == recording_id, Practice.owner_id == owner_id)
    )
    if recording is None:
        raise AppError("RECORDING_NOT_FOUND", "录音不存在或不属于当前设备。", 404)
    return recording


def job_response(job: AnalysisJob) -> AnalysisJobResponse:
    return AnalysisJobResponse(
        id=job.id,
        recording_id=job.recording_id,
        provider=job.provider,
        status=job.status,
        error_code=job.error_code,
        error_message=job.error_message,
        feedback_id=job.feedback.id if job.feedback else None,
        created_at=job.created_at,
        started_at=job.started_at,
        completed_at=job.completed_at,
    )


@router.get("/health", response_model=HealthResponse)
def health(session: Session = Depends(get_db), settings: Settings = Depends(get_settings)) -> HealthResponse:
    session.execute(text("SELECT 1"))
    provider = get_provider(settings)
    return HealthResponse(
        status="ok",
        database="ok",
        analysis_provider=provider.name,
        provider_ready=provider.ready,
    )


@router.post("/practices", response_model=PracticeResponse, status_code=201)
def create_practice(
    payload: PracticeCreate,
    owner_id: str = Depends(require_client_id),
    session: Session = Depends(get_db),
) -> Practice:
    practice = Practice(owner_id=owner_id, **payload.model_dump(mode="json"))
    session.add(practice)
    session.commit()
    session.refresh(practice)
    return practice


@router.get("/practices/{practice_id}", response_model=PracticeResponse)
def get_practice(
    practice_id: str,
    owner_id: str = Depends(require_client_id),
    session: Session = Depends(get_db),
) -> Practice:
    return owned_practice(session, practice_id, owner_id)


@router.post("/practices/{practice_id}/assist", response_model=AssistResponse, status_code=201)
def request_assist(
    practice_id: str,
    payload: AssistRequest,
    owner_id: str = Depends(require_client_id),
    session: Session = Depends(get_db),
) -> AssistResponse:
    practice = owned_practice(session, practice_id, owner_id)
    if practice.assist_mode == "none":
        raise AppError("ASSIST_DISABLED", "本次练习未开启提示。", 409)
    question, keywords, example = build_assist(
        practice.scenario_type,
        payload.elapsed_seconds,
        practice.target_duration_seconds,
        practice.required_points,
    )
    event = AssistEvent(
        practice_id=practice.id,
        elapsed_seconds=payload.elapsed_seconds,
        structure_question=question,
        keywords=keywords,
    )
    session.add(event)
    session.commit()
    session.refresh(event)
    return AssistResponse(
        event_id=event.id,
        structure_question=question if practice.assist_mode in {"structure", "both"} else None,
        keywords=keywords if practice.assist_mode in {"keywords", "both"} else [],
        example_sentence=example if practice.assist_mode in {"structure", "both"} else None,
    )


@router.post("/practices/{practice_id}/recordings", response_model=RecordingResponse, status_code=201)
async def upload_recording(
    practice_id: str,
    file: UploadFile = File(...),
    duration_seconds: float = Form(..., ge=1, le=600),
    retain_audio: bool = Form(...),
    metrics_json: str = Form(default="{}"),
    owner_id: str = Depends(require_client_id),
    session: Session = Depends(get_db),
    settings: Settings = Depends(get_settings),
) -> Recording:
    practice = owned_practice(session, practice_id, owner_id)
    if practice.status == "recording_uploaded":
        available_recording_id = session.scalar(
            select(Recording.id)
            .where(
                Recording.practice_id == practice.id,
                Recording.relative_path.is_not(None),
            )
            .limit(1)
        )
        if available_recording_id:
            raise AppError("RECORDING_ALREADY_UPLOADED", "本次练习已上传录音。", 409)
    metrics = parse_metrics(metrics_json)
    filename, mime_type, size_bytes = await save_upload(
        file,
        settings.data_dir / "recordings",
        settings.max_upload_bytes,
    )
    recording = Recording(
        practice_id=practice.id,
        relative_path=filename,
        mime_type=mime_type,
        size_bytes=size_bytes,
        duration_seconds=duration_seconds,
        metrics=metrics,
        retain_audio=retain_audio,
        status="uploaded",
    )
    practice.status = "recording_uploaded"
    session.add(recording)
    try:
        session.commit()
    except Exception:
        session.rollback()
        delete_recording(settings.data_dir, filename)
        raise
    session.refresh(recording)
    return recording


@router.post("/recordings/{recording_id}/analysis-jobs", response_model=AnalysisJobResponse, status_code=202)
def create_analysis_job(
    recording_id: str,
    background_tasks: BackgroundTasks,
    owner_id: str = Depends(require_client_id),
    session: Session = Depends(get_db),
    settings: Settings = Depends(get_settings),
) -> AnalysisJobResponse:
    recording = owned_recording(session, recording_id, owner_id)
    active = session.scalar(
        select(AnalysisJob)
        .options(selectinload(AnalysisJob.feedback))
        .where(AnalysisJob.recording_id == recording.id, AnalysisJob.status.in_(["queued", "processing"]))
        .order_by(AnalysisJob.created_at.desc())
    )
    if active:
        return job_response(active)
    completed = session.scalar(
        select(AnalysisJob)
        .options(selectinload(AnalysisJob.feedback))
        .where(AnalysisJob.recording_id == recording.id, AnalysisJob.status == "completed")
        .order_by(AnalysisJob.created_at.desc())
    )
    if completed:
        return job_response(completed)
    if not recording.relative_path:
        raise AppError("AUDIO_MISSING", "录音文件已删除，无法重新分析。", 409)
    job = AnalysisJob(recording_id=recording.id, provider=settings.analysis_provider, status="queued")
    session.add(job)
    session.commit()
    session.refresh(job)
    background_tasks.add_task(run_analysis_job, job.id, settings)
    return job_response(job)


@router.get("/recordings/{recording_id}/audio")
def get_recording_audio(
    recording_id: str,
    owner_id: str = Depends(require_client_id),
    session: Session = Depends(get_db),
    settings: Settings = Depends(get_settings),
) -> FileResponse:
    recording = owned_recording(session, recording_id, owner_id)
    if not recording.retain_audio or not recording.relative_path:
        raise AppError("AUDIO_NOT_RETAINED", "这段录音未保留，无法再次回放。", 404)
    recordings_dir = (settings.data_dir / "recordings").resolve()
    audio_path = (recordings_dir / recording.relative_path).resolve()
    if audio_path.parent != recordings_dir or not audio_path.is_file():
        raise AppError("AUDIO_MISSING", "保留的录音文件暂时无法读取。", 404)
    return FileResponse(
        audio_path,
        media_type=recording.mime_type,
        headers={"Cache-Control": "private, no-store"},
    )


@router.get("/analysis-jobs/{job_id}", response_model=AnalysisJobResponse)
def get_analysis_job(
    job_id: str,
    owner_id: str = Depends(require_client_id),
    session: Session = Depends(get_db),
) -> AnalysisJobResponse:
    job = session.scalar(
        select(AnalysisJob)
        .options(selectinload(AnalysisJob.feedback))
        .join(AnalysisJob.recording)
        .join(Recording.practice)
        .where(AnalysisJob.id == job_id, Practice.owner_id == owner_id)
    )
    if job is None:
        raise AppError("ANALYSIS_JOB_NOT_FOUND", "分析任务不存在或不属于当前设备。", 404)
    return job_response(job)


@router.get("/feedback/latest", response_model=LatestReportResponse)
def get_latest_report(
    owner_id: str = Depends(require_client_id),
    session: Session = Depends(get_db),
) -> LatestReportResponse:
    latest = session.execute(
        select(Feedback.id, Practice.id, Recording.duration_seconds)
        .join(Feedback.job)
        .join(AnalysisJob.recording)
        .join(Recording.practice)
        .where(Practice.owner_id == owner_id, AnalysisJob.status == "completed")
        .order_by(Feedback.created_at.desc(), Feedback.id.desc())
        .limit(1)
    ).first()
    if latest is None:
        raise AppError("REPORT_NOT_FOUND", "当前设备还没有已完成的练习报告。", 404)
    return LatestReportResponse(
        feedback_id=latest[0],
        practice_id=latest[1],
        duration_seconds=latest[2],
    )


@router.get("/feedback/{feedback_id}", response_model=FeedbackResponse)
def get_feedback(
    feedback_id: str,
    owner_id: str = Depends(require_client_id),
    session: Session = Depends(get_db),
) -> FeedbackResponse:
    feedback = session.scalar(
        select(Feedback)
        .join(Feedback.job)
        .join(AnalysisJob.recording)
        .join(Recording.practice)
        .where(Feedback.id == feedback_id, Practice.owner_id == owner_id)
    )
    if feedback is None:
        raise AppError("FEEDBACK_NOT_FOUND", "反馈不存在或不属于当前设备。", 404)
    return FeedbackResponse(
        id=feedback.id,
        analysis_job_id=feedback.analysis_job_id,
        transcript=[TranscriptSegment.model_validate(item) for item in feedback.transcript],
        content=FeedbackPayload.model_validate(feedback.content),
        provider=feedback.provider,
        model=feedback.model,
        prompt_version=feedback.prompt_version,
        created_at=feedback.created_at,
    )


@router.delete("/practices/{practice_id}", status_code=204)
def delete_practice(
    practice_id: str,
    confirm: bool = Query(default=False),
    owner_id: str = Depends(require_client_id),
    session: Session = Depends(get_db),
    settings: Settings = Depends(get_settings),
) -> None:
    if not confirm:
        raise AppError("DELETE_CONFIRMATION_REQUIRED", "删除练习前需要明确确认。", 409)
    practice = session.scalar(
        select(Practice)
        .options(selectinload(Practice.recordings))
        .where(Practice.id == practice_id, Practice.owner_id == owner_id)
    )
    if practice is None:
        raise AppError("PRACTICE_NOT_FOUND", "练习不存在或不属于当前设备。", 404)
    paths = [recording.relative_path for recording in practice.recordings]
    session.delete(practice)
    session.commit()
    for path in paths:
        delete_recording(settings.data_dir, path)

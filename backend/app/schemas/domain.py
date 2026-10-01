from datetime import datetime
from enum import StrEnum
from typing import Any

from pydantic import BaseModel, ConfigDict, Field, field_validator


class ScenarioType(StrEnum):
    SELF_INTRO = "self_intro"
    WORK_REPORT = "work_report"
    SPEECH = "speech"
    CUSTOM = "custom"


class AssistMode(StrEnum):
    NONE = "none"
    STRUCTURE = "structure"
    KEYWORDS = "keywords"
    BOTH = "both"


class PracticeCreate(BaseModel):
    scenario_type: ScenarioType
    title: str = Field(min_length=1, max_length=120)
    audience: str = Field(default="", max_length=120)
    goal: str = Field(default="", max_length=300)
    target_duration_seconds: int = Field(ge=30, le=600)
    required_points: list[str] = Field(default_factory=list, max_length=5)
    assist_mode: AssistMode = AssistMode.BOTH

    @field_validator("required_points")
    @classmethod
    def validate_required_points(cls, value: list[str]) -> list[str]:
        cleaned = [item.strip() for item in value if item.strip()]
        if any(len(item) > 80 for item in cleaned):
            raise ValueError("required point is too long")
        return cleaned


class PracticeResponse(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: str
    scenario_type: str
    title: str
    audience: str
    goal: str
    target_duration_seconds: int
    required_points: list[str]
    assist_mode: str
    status: str
    created_at: datetime


class AssistRequest(BaseModel):
    elapsed_seconds: float = Field(ge=0, le=600)


class AssistResponse(BaseModel):
    event_id: str
    structure_question: str | None
    keywords: list[str] = Field(max_length=3)
    example_sentence: str | None = Field(default=None, max_length=200)


class RecordingResponse(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: str
    practice_id: str
    mime_type: str
    size_bytes: int
    duration_seconds: float
    retain_audio: bool
    status: str
    created_at: datetime


class AnalysisJobResponse(BaseModel):
    id: str
    recording_id: str
    provider: str
    status: str
    error_code: str | None = None
    error_message: str | None = None
    feedback_id: str | None = None
    created_at: datetime
    started_at: datetime | None = None
    completed_at: datetime | None = None


class TranscriptSegment(BaseModel):
    start_seconds: float = Field(ge=0)
    end_seconds: float = Field(ge=0)
    text: str = Field(min_length=1)
    confidence: float | None = Field(default=None, ge=0, le=1)


class Evidence(BaseModel):
    start_seconds: float | None = Field(default=None, ge=0)
    quote: str = Field(default="", max_length=240)


class FeedbackItem(BaseModel):
    title: str = Field(min_length=1, max_length=80)
    detail: str = Field(min_length=1, max_length=500)
    action: str | None = Field(default=None, max_length=300)
    evidence: Evidence | None = None


class DimensionScore(BaseModel):
    dimension: str = Field(min_length=1, max_length=40)
    level: int | None = Field(default=None, ge=1, le=5)
    confidence: float = Field(ge=0, le=1)
    note: str = Field(max_length=240)


class FeedbackPayload(BaseModel):
    summary: str = Field(min_length=1, max_length=500)
    completion: dict[str, Any]
    strengths: list[FeedbackItem] = Field(min_length=1, max_length=3)
    improvements: list[FeedbackItem] = Field(min_length=1, max_length=3)
    next_practice: str = Field(min_length=1, max_length=300)
    dimensions: list[DimensionScore] = Field(max_length=7)


class FeedbackResponse(BaseModel):
    id: str
    analysis_job_id: str
    transcript: list[TranscriptSegment]
    content: FeedbackPayload
    provider: str
    model: str
    prompt_version: str
    created_at: datetime


class LatestReportResponse(BaseModel):
    feedback_id: str
    practice_id: str
    duration_seconds: float


class HealthResponse(BaseModel):
    status: str
    database: str
    analysis_provider: str
    provider_ready: bool

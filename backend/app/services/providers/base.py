from abc import ABC, abstractmethod
from pathlib import Path
from typing import Any

from pydantic import BaseModel

from app.schemas.domain import FeedbackPayload, TranscriptSegment


class ProviderResult(BaseModel):
    transcript: list[TranscriptSegment]
    feedback: FeedbackPayload
    provider: str
    model: str
    prompt_version: str = "feedback_v1"


class ProviderError(Exception):
    def __init__(self, code: str, message: str) -> None:
        super().__init__(message)
        self.code = code
        self.message = message


class AnalysisProvider(ABC):
    name: str
    ready: bool

    @abstractmethod
    async def analyze(self, audio_path: Path, context: dict[str, Any]) -> ProviderResult:
        raise NotImplementedError

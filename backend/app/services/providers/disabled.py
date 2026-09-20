from pathlib import Path
from typing import Any

from app.services.providers.base import AnalysisProvider, ProviderError, ProviderResult


class DisabledAnalysisProvider(AnalysisProvider):
    name = "disabled"
    ready = False

    async def analyze(self, audio_path: Path, context: dict[str, Any]) -> ProviderResult:
        del audio_path, context
        raise ProviderError(
            "PROVIDER_NOT_CONFIGURED",
            "尚未接入真实语音转写与反馈服务，录音已安全保存，可在接入后重新分析。",
        )

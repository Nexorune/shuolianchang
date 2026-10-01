import asyncio
import json
import logging
import math
import mimetypes
import time
from pathlib import Path
from typing import Any

import httpx
from pydantic import ValidationError

from app.core.config import Settings
from app.schemas.domain import FeedbackPayload, TranscriptSegment
from app.services.providers.base import AnalysisProvider, ProviderError, ProviderResult
from app.services.providers.quality import (
    extract_json_object,
    transcript_metrics,
    validate_feedback_evidence,
    validate_no_new_numbers,
)


PROMPT_PATH = Path(__file__).resolve().parents[1] / "prompts" / "feedback_v2.md"
logger = logging.getLogger(__name__)


class FeedbackValidationFailure(Exception):
    def __init__(self, stage: str, fields: tuple[str, ...] = ()) -> None:
        super().__init__(stage)
        self.stage = stage
        self.fields = fields


def feedback_json_schema() -> dict[str, Any]:
    evidence = {
        "type": "object",
        "properties": {
            "start_seconds": {"type": ["number", "null"], "minimum": 0},
            "quote": {"type": "string", "maxLength": 240},
        },
        "required": ["start_seconds", "quote"],
        "additionalProperties": False,
    }
    item = {
        "type": "object",
        "properties": {
            "title": {"type": "string", "minLength": 1, "maxLength": 80},
            "detail": {"type": "string", "minLength": 1, "maxLength": 500},
            "action": {"type": ["string", "null"], "maxLength": 300},
            "evidence": {"anyOf": [evidence, {"type": "null"}]},
        },
        "required": ["title", "detail", "action", "evidence"],
        "additionalProperties": False,
    }
    return {
        "type": "object",
        "properties": {
            "summary": {"type": "string", "minLength": 1, "maxLength": 500},
            "completion": {
                "type": "object",
                "properties": {
                    "goal_met": {"type": "boolean"},
                    "covered_required_points": {"type": "array", "items": {"type": "string"}},
                    "missing_required_points": {"type": "array", "items": {"type": "string"}},
                    "duration_seconds": {"type": "number", "minimum": 0},
                    "target_duration_seconds": {"type": "number", "minimum": 0},
                },
                "required": [
                    "goal_met",
                    "covered_required_points",
                    "missing_required_points",
                    "duration_seconds",
                    "target_duration_seconds",
                ],
                "additionalProperties": False,
            },
            "strengths": {"type": "array", "items": item, "minItems": 1, "maxItems": 3},
            "improvements": {"type": "array", "items": item, "minItems": 1, "maxItems": 3},
            "next_practice": {"type": "string", "minLength": 1, "maxLength": 300},
            "dimensions": {
                "type": "array",
                "maxItems": 7,
                "items": {
                    "type": "object",
                    "properties": {
                        "dimension": {"type": "string", "minLength": 1, "maxLength": 40},
                        "level": {
                            "anyOf": [
                                {"type": "integer", "minimum": 1, "maximum": 5},
                                {"type": "null"},
                            ]
                        },
                        "confidence": {"type": "number", "minimum": 0, "maximum": 1},
                        "note": {"type": "string", "maxLength": 240},
                    },
                    "required": ["dimension", "level", "confidence", "note"],
                    "additionalProperties": False,
                },
            },
        },
        "required": [
            "summary",
            "completion",
            "strengths",
            "improvements",
            "next_practice",
            "dimensions",
        ],
        "additionalProperties": False,
    }


class AihubmixAnalysisProvider(AnalysisProvider):
    name = "aihubmix"

    def __init__(
        self,
        settings: Settings,
        transport: httpx.AsyncBaseTransport | None = None,
    ) -> None:
        self.settings = settings
        self._transport = transport
        self._api_key = (
            settings.aihubmix_api_key.get_secret_value().strip()
            if settings.aihubmix_api_key is not None
            else ""
        )
        self.ready = bool(self._api_key)

    async def analyze(self, audio_path: Path, context: dict[str, Any]) -> ProviderResult:
        if not self.ready:
            raise ProviderError(
                "PROVIDER_NOT_CONFIGURED",
                "AIHubMix API Key 尚未配置，请配置后重新提交。",
            )
        if audio_path.stat().st_size > self.settings.aihubmix_max_audio_bytes:
            raise ProviderError(
                "AUDIO_TOO_LARGE_FOR_PROVIDER",
                "录音超过 AIHubMix 语音转写的 25MB 限制，请缩短后重新录制。",
            )

        timeout = httpx.Timeout(self.settings.analysis_timeout_seconds)
        headers = {"Authorization": f"Bearer {self._api_key}"}
        try:
            async with httpx.AsyncClient(
                base_url=self.settings.aihubmix_base_url.rstrip("/"),
                headers=headers,
                timeout=timeout,
                transport=self._transport,
            ) as client:
                transcript = await self._transcribe(client, audio_path, context)
                if not transcript:
                    raise ProviderError(
                        "NO_SPEECH_DETECTED",
                        "没有识别到清晰语音，请靠近麦克风重新录制。",
                    )
                duration = float(
                    context.get("recording_duration_seconds") or transcript[-1].end_seconds
                )
                metrics = transcript_metrics(transcript, duration)
                feedback = await self._generate_feedback(client, context, transcript, metrics)
        except ProviderError:
            raise
        except httpx.TimeoutException as exc:
            raise ProviderError("ANALYSIS_TIMEOUT", "云端分析超时，请稍后重试。") from exc
        except httpx.HTTPStatusError as exc:
            raise self._http_error(exc.response.status_code) from exc
        except (httpx.RequestError, OSError) as exc:
            raise ProviderError("PROVIDER_UNAVAILABLE", "AIHubMix 服务暂时不可用，请稍后重试。") from exc

        return ProviderResult(
            transcript=transcript,
            feedback=feedback,
            provider=self.name,
            model=(
                f"{self.settings.aihubmix_transcription_model} + "
                f"{self.settings.aihubmix_feedback_model}"
            ),
            prompt_version="feedback_v2",
        )

    async def _transcribe(
        self,
        client: httpx.AsyncClient,
        audio_path: Path,
        context: dict[str, Any],
    ) -> list[TranscriptSegment]:
        started_at = time.perf_counter()
        response = await client.post(
            "/audio/transcriptions",
            files={
                "file": (
                    audio_path.name,
                    audio_path.read_bytes(),
                    mimetypes.guess_type(audio_path.name)[0] or "application/octet-stream",
                )
            },
            data={
                "model": self.settings.aihubmix_transcription_model,
                "language": "zh",
                "prompt": "请忠实转写普通话，保留口头填充词、重复和原始措辞，不要润色。",
                "response_format": "verbose_json",
                "temperature": "0.2",
                "timestamp_granularities[]": "segment",
            },
        )
        response.raise_for_status()
        payload = response.json()
        segments = []
        for item in payload.get("segments") or []:
            text = str(item.get("text") or "").strip()
            if not text:
                continue
            avg_logprob = item.get("avg_logprob")
            confidence = None
            if isinstance(avg_logprob, (int, float)):
                confidence = round(min(1.0, max(0.0, math.exp(float(avg_logprob)))), 3)
            segments.append(
                TranscriptSegment(
                    start_seconds=max(0.0, float(item.get("start") or 0)),
                    end_seconds=max(0.0, float(item.get("end") or 0)),
                    text=text,
                    confidence=confidence,
                )
            )
        if segments:
            logger.info(
                "AIHubMix transcription completed model=%s duration_ms=%d segments=%d",
                self.settings.aihubmix_transcription_model,
                round((time.perf_counter() - started_at) * 1000),
                len(segments),
            )
            return segments

        text = str(payload.get("text") or "").strip()
        if not text:
            return []
        logger.info(
            "AIHubMix transcription completed model=%s duration_ms=%d segments=1",
            self.settings.aihubmix_transcription_model,
            round((time.perf_counter() - started_at) * 1000),
        )
        return [
            TranscriptSegment(
                start_seconds=0,
                end_seconds=max(0.0, float(context.get("recording_duration_seconds") or 0)),
                text=text,
            )
        ]

    async def _generate_feedback(
        self,
        client: httpx.AsyncClient,
        context: dict[str, Any],
        transcript: list[TranscriptSegment],
        metrics: dict[str, Any],
    ) -> FeedbackPayload:
        input_payload = {
            "task": {
                key: context.get(key)
                for key in (
                    "scenario_type",
                    "title",
                    "audience",
                    "goal",
                    "target_duration_seconds",
                    "required_points",
                    "recording_duration_seconds",
                )
            },
            "transcript": [segment.model_dump() for segment in transcript],
            "deterministic_metrics": metrics,
        }
        messages = [
            {"role": "system", "content": PROMPT_PATH.read_text(encoding="utf-8")},
            {
                "role": "user",
                "content": "请根据以下真实输入生成反馈 JSON：\n"
                + json.dumps(input_payload, ensure_ascii=False),
            },
        ]
        last_error: Exception | None = None
        for attempt in range(2):
            started_at = time.perf_counter()
            response = await client.post(
                "/chat/completions",
                json={
                    "model": self.settings.aihubmix_feedback_model,
                    "messages": messages,
                    "temperature": 0.2,
                    "max_tokens": self.settings.feedback_max_tokens,
                    "response_format": {
                        "type": "json_schema",
                        "json_schema": {
                            "name": "expression_coach_feedback",
                            "strict": True,
                            "schema": feedback_json_schema(),
                        },
                    },
                },
            )
            response.raise_for_status()
            degraded = response.headers.get("X-Structured-Output-Degraded")
            if degraded:
                raise ProviderError(
                    "STRUCTURED_OUTPUT_UNAVAILABLE",
                    "当前反馈模型不支持严格结构输出，请更换模型后重试。",
                )
            payload = response.json()
            usage = payload.get("usage") or {}
            logger.info(
                "AIHubMix feedback completed model=%s duration_ms=%d attempt=%d prompt_tokens=%s completion_tokens=%s",
                self.settings.aihubmix_feedback_model,
                round((time.perf_counter() - started_at) * 1000),
                attempt + 1,
                usage.get("prompt_tokens"),
                usage.get("completion_tokens"),
            )
            choice = (payload.get("choices") or [{}])[0]
            raw = str((choice.get("message") or {}).get("content") or "")
            try:
                feedback = self._validate_feedback(
                    raw,
                    transcript,
                    input_payload,
                    duration_seconds=metrics["duration_seconds"],
                    target_duration_seconds=context.get("target_duration_seconds"),
                )
                return feedback
            except FeedbackValidationFailure as exc:
                last_error = exc
                logger.warning(
                    "AIHubMix feedback validation failed validation_stage=%s fields=%s attempt=%d finish_reason=%s",
                    exc.stage,
                    ",".join(exc.fields) or "-",
                    attempt + 1,
                    choice.get("finish_reason") or "unknown",
                )
                messages.append({"role": "assistant", "content": raw})
                if attempt == 0:
                    messages.append(
                        {
                            "role": "user",
                            "content": self._validation_retry_instruction(exc),
                        }
                    )
                if choice.get("finish_reason") == "length":
                    break
                await asyncio.sleep(0)
        raise ProviderError(
            "INVALID_MODEL_OUTPUT",
            "云端模型返回的反馈未通过校验，请重新提交。",
        ) from last_error

    @staticmethod
    def _validate_feedback(
        raw: str,
        transcript: list[TranscriptSegment],
        input_payload: dict[str, Any],
        duration_seconds: float,
        target_duration_seconds: int | None,
    ) -> FeedbackPayload:
        try:
            parsed = extract_json_object(raw)
        except (ValueError, json.JSONDecodeError) as exc:
            raise FeedbackValidationFailure("json") from exc

        try:
            feedback = FeedbackPayload.model_validate(parsed)
        except ValidationError as exc:
            fields = tuple(
                sorted(
                    {
                        ".".join(str(part) for part in error["loc"])
                        for error in exc.errors(include_input=False)
                    }
                )
            )
            raise FeedbackValidationFailure("schema", fields) from exc

        feedback.completion["duration_seconds"] = duration_seconds
        feedback.completion["target_duration_seconds"] = target_duration_seconds

        try:
            validate_feedback_evidence(feedback, transcript)
        except ValueError as exc:
            raise FeedbackValidationFailure("evidence") from exc

        try:
            validate_no_new_numbers(feedback, input_payload)
        except ValueError as exc:
            raise FeedbackValidationFailure("numbers") from exc

        return feedback

    @staticmethod
    def _validation_retry_instruction(error: FeedbackValidationFailure) -> str:
        if error.stage == "numbers":
            return (
                "上次输出在数字真实性校验中失败。请删除 summary、strengths、"
                "improvements 的 title/detail、dimensions.note 和 completion 等描述性字段中"
                "所有原始输入没有出现的数字；不得新造日期、金额、比例、天数或业务数据。"
                "练习动作数字只能放在 action 或 next_practice，并明确作为练习约束。"
                "请只返回修正后的完整 JSON。"
            )
        if error.stage == "evidence":
            return (
                "上次输出的证据未通过校验。每条 improvement 都必须有 action 和 evidence，"
                "evidence.quote 必须逐字复制转写中的连续原文，不得改写。"
                "请只返回修正后的完整 JSON。"
            )
        if error.stage == "schema":
            fields = "、".join(error.fields) or "未知字段"
            return (
                f"上次输出不符合 JSON Schema，问题字段为：{fields}。"
                "请严格按既定 schema 修正，并只返回完整 JSON。"
            )
        return "上次输出不是有效 JSON。请严格按既定 schema 只返回一个完整 JSON 对象。"

    @staticmethod
    def _http_error(status_code: int) -> ProviderError:
        if status_code in {401, 403}:
            return ProviderError("PROVIDER_AUTH_FAILED", "AIHubMix API Key 无效或无权限。")
        if status_code == 402:
            return ProviderError("PROVIDER_BALANCE_REQUIRED", "AIHubMix 账户余额不足。")
        if status_code == 429:
            return ProviderError("PROVIDER_RATE_LIMITED", "AIHubMix 请求过于频繁，请稍后重试。")
        return ProviderError("PROVIDER_FAILED", "AIHubMix 分析失败，请稍后重试。")

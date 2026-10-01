import json
import logging
from pathlib import Path

import httpx
import pytest

from app.core.config import Settings
from app.services.providers.aihubmix import (
    PROMPT_PATH,
    AihubmixAnalysisProvider,
    feedback_json_schema,
)
from app.services.providers.base import ProviderError


def provider_settings(tmp_path: Path, api_key: str | None = "test-key") -> Settings:
    return Settings(
        analysis_provider="aihubmix",
        aihubmix_api_key=api_key,
        aihubmix_transcription_model="whisper-large-v3-turbo",
        aihubmix_feedback_model="gpt-5.4-mini",
        data_dir=tmp_path,
    )


def feedback_response() -> dict[str, object]:
    content = {
        "summary": "完成了进度与风险说明。",
        "completion": {
            "goal_met": True,
            "covered_required_points": ["当前进度", "风险"],
            "missing_required_points": [],
            "duration_seconds": 12,
            "target_duration_seconds": 60,
        },
        "strengths": [
            {
                "title": "进度明确",
                "detail": "直接说明了当前进度。",
                "action": None,
                "evidence": {"start_seconds": 0, "quote": "项目目前按计划推进"},
            }
        ],
        "improvements": [
            {
                "title": "补充影响",
                "detail": "风险对目标的影响还不明确。",
                "action": "下一遍在风险后紧接着说明影响。",
                "evidence": {"start_seconds": 4, "quote": "但是存在风险"},
            }
        ],
        "next_practice": "用30秒先说结论，再补充风险影响。",
        "dimensions": [
            {"dimension": "结构", "level": 4, "confidence": 0.8, "note": "进度与风险顺序清楚。"}
        ],
    }
    return {
        "choices": [
            {
                "message": {"content": json.dumps(content, ensure_ascii=False)},
                "finish_reason": "stop",
            }
        ]
    }


def test_feedback_prompt_has_no_fake_numeric_examples() -> None:
    prompt = PROMPT_PATH.read_text(encoding="utf-8")
    assert '"duration_seconds": 60' not in prompt
    assert "12.5" not in prompt
    assert "00:42" not in prompt


@pytest.mark.asyncio
async def test_aihubmix_provider_transcribes_and_validates_feedback(tmp_path: Path) -> None:
    requests: list[str] = []

    async def handler(request: httpx.Request) -> httpx.Response:
        requests.append(request.url.path)
        assert request.headers["authorization"] == "Bearer test-key"
        if request.url.path == "/v1/audio/transcriptions":
            body = await request.aread()
            assert b'whisper-large-v3-turbo' in body
            return httpx.Response(
                200,
                json={
                    "text": "项目目前按计划推进，但是存在风险。",
                    "segments": [
                        {
                            "start": 0,
                            "end": 4,
                            "text": "项目目前按计划推进",
                            "avg_logprob": -0.1,
                        },
                        {
                            "start": 4,
                            "end": 8,
                            "text": "但是存在风险",
                            "avg_logprob": -0.2,
                        },
                    ],
                },
            )
        assert request.url.path == "/v1/chat/completions"
        payload = json.loads((await request.aread()).decode())
        assert payload["model"] == "gpt-5.4-mini"
        assert payload["response_format"]["type"] == "json_schema"
        assert payload["response_format"]["json_schema"]["strict"] is True
        return httpx.Response(200, json=feedback_response())

    audio_path = tmp_path / "recording.webm"
    audio_path.write_bytes(b"audio")
    provider = AihubmixAnalysisProvider(
        provider_settings(tmp_path),
        transport=httpx.MockTransport(handler),
    )
    result = await provider.analyze(
        audio_path,
        {
            "scenario_type": "work_report",
            "title": "项目进展汇报",
            "audience": "直属领导",
            "goal": "说明当前风险",
            "target_duration_seconds": 60,
            "required_points": ["当前进度", "风险"],
            "recording_duration_seconds": 12,
        },
    )

    assert requests == ["/v1/audio/transcriptions", "/v1/chat/completions"]
    assert result.provider == "aihubmix"
    assert result.model == "whisper-large-v3-turbo + gpt-5.4-mini"
    assert result.transcript[0].confidence == 0.905
    assert result.feedback.completion["duration_seconds"] == 12
    assert result.feedback.improvements[0].evidence is not None


@pytest.mark.asyncio
async def test_aihubmix_provider_requires_key(tmp_path: Path) -> None:
    provider = AihubmixAnalysisProvider(provider_settings(tmp_path, api_key=None))
    audio_path = tmp_path / "recording.webm"
    audio_path.write_bytes(b"audio")
    with pytest.raises(ProviderError, match="API Key") as error:
        await provider.analyze(audio_path, {})
    assert error.value.code == "PROVIDER_NOT_CONFIGURED"


@pytest.mark.asyncio
async def test_aihubmix_provider_maps_auth_errors(tmp_path: Path) -> None:
    async def handler(_request: httpx.Request) -> httpx.Response:
        return httpx.Response(401, json={"error": {"message": "secret upstream detail"}})

    audio_path = tmp_path / "recording.webm"
    audio_path.write_bytes(b"audio")
    provider = AihubmixAnalysisProvider(
        provider_settings(tmp_path),
        transport=httpx.MockTransport(handler),
    )
    with pytest.raises(ProviderError) as error:
        await provider.analyze(audio_path, {"recording_duration_seconds": 1})
    assert error.value.code == "PROVIDER_AUTH_FAILED"
    assert "secret upstream detail" not in error.value.message


@pytest.mark.asyncio
async def test_aihubmix_provider_logs_safe_validation_stage(
    tmp_path: Path, caplog: pytest.LogCaptureFixture
) -> None:
    invalid_feedback = feedback_response()
    content = json.loads(invalid_feedback["choices"][0]["message"]["content"])
    content["improvements"][0]["evidence"]["quote"] = "不应出现在日志里的模型原文"
    invalid_feedback["choices"][0]["message"]["content"] = json.dumps(
        content, ensure_ascii=False
    )

    async def handler(request: httpx.Request) -> httpx.Response:
        if request.url.path == "/v1/audio/transcriptions":
            return httpx.Response(
                200,
                json={
                    "segments": [
                        {"start": 0, "end": 4, "text": "项目目前按计划推进"},
                        {"start": 4, "end": 8, "text": "但是存在风险"},
                    ]
                },
            )
        return httpx.Response(200, json=invalid_feedback)

    audio_path = tmp_path / "recording.webm"
    audio_path.write_bytes(b"audio")
    provider = AihubmixAnalysisProvider(
        provider_settings(tmp_path),
        transport=httpx.MockTransport(handler),
    )

    with caplog.at_level(logging.WARNING), pytest.raises(ProviderError) as error:
        await provider.analyze(
            audio_path,
            {
                "target_duration_seconds": 60,
                "recording_duration_seconds": 8,
            },
        )

    assert error.value.code == "INVALID_MODEL_OUTPUT"
    assert "validation_stage=evidence" in caplog.text
    assert "attempt=1" in caplog.text
    assert "attempt=2" in caplog.text
    assert "不应出现在日志里的模型原文" not in caplog.text


@pytest.mark.asyncio
async def test_aihubmix_provider_repairs_unsupported_numbers_on_retry(tmp_path: Path) -> None:
    invalid_feedback = feedback_response()
    invalid_content = json.loads(invalid_feedback["choices"][0]["message"]["content"])
    invalid_content["improvements"][0]["detail"] = "风险影响可以拆成3个方面。"
    invalid_feedback["choices"][0]["message"]["content"] = json.dumps(
        invalid_content, ensure_ascii=False
    )
    chat_attempts = 0

    async def handler(request: httpx.Request) -> httpx.Response:
        nonlocal chat_attempts
        if request.url.path == "/v1/audio/transcriptions":
            return httpx.Response(
                200,
                json={
                    "segments": [
                        {"start": 0, "end": 4, "text": "项目目前按计划推进"},
                        {"start": 4, "end": 8, "text": "但是存在风险"},
                    ]
                },
            )

        chat_attempts += 1
        payload = json.loads((await request.aread()).decode())
        if chat_attempts == 1:
            return httpx.Response(200, json=invalid_feedback)
        assert "描述性字段" in payload["messages"][-1]["content"]
        return httpx.Response(200, json=feedback_response())

    audio_path = tmp_path / "recording.webm"
    audio_path.write_bytes(b"audio")
    provider = AihubmixAnalysisProvider(
        provider_settings(tmp_path),
        transport=httpx.MockTransport(handler),
    )

    result = await provider.analyze(
        audio_path,
        {
            "target_duration_seconds": 60,
            "recording_duration_seconds": 8,
        },
    )

    assert chat_attempts == 2
    assert result.feedback.completion["duration_seconds"] == 8


def test_feedback_schema_is_strict_for_every_object() -> None:
    schema = feedback_json_schema()
    assert schema["additionalProperties"] is False
    assert schema["properties"]["completion"]["additionalProperties"] is False
    item = schema["properties"]["improvements"]["items"]
    assert item["additionalProperties"] is False
    evidence = item["properties"]["evidence"]["anyOf"][0]
    assert evidence["additionalProperties"] is False

import json

import pytest

from app.schemas.domain import Evidence, FeedbackItem, FeedbackPayload, TranscriptSegment
from app.services.providers.quality import (
    extract_json_object,
    normalize_and_snap_evidence,
    transcript_metrics,
    validate_feedback_evidence,
    validate_no_new_numbers,
)


def test_extract_json_accepts_plain_and_fenced_objects() -> None:
    payload = {"summary": "完成了一次练习"}
    assert extract_json_object(json.dumps(payload, ensure_ascii=False)) == payload
    assert extract_json_object(f"```json\n{json.dumps(payload, ensure_ascii=False)}\n```") == payload


def test_extract_json_rejects_non_json_output() -> None:
    with pytest.raises(ValueError):
        extract_json_object("这不是结构化结果")


def test_transcript_metrics_are_deterministic() -> None:
    segments = [
        TranscriptSegment(start_seconds=0, end_seconds=2, text="嗯，当前进度完成。", confidence=0.9),
        TranscriptSegment(start_seconds=3, end_seconds=5, text="然后下一步处理风险。", confidence=0.8),
    ]
    metrics = transcript_metrics(segments, 10)
    assert metrics["duration_seconds"] == 10
    assert metrics["filler_words"] == {"嗯": 1, "然后": 1}
    assert metrics["long_pauses"] == [{"at_seconds": 3.0, "duration_seconds": 1.0}]


def test_feedback_evidence_must_quote_transcript() -> None:
    transcript = [TranscriptSegment(start_seconds=0, end_seconds=2, text="项目目前按计划推进。")]
    feedback = FeedbackPayload(
        summary="完成了进度说明。",
        completion={},
        strengths=[FeedbackItem(title="有结论", detail="先说明了进度。")],
        improvements=[
            FeedbackItem(
                title="补充依据",
                detail="当前缺少依据。",
                action="下一遍补一句依据。",
                evidence=Evidence(start_seconds=0, quote="并不存在的原话"),
            )
        ],
        next_practice="补充一条依据。",
        dimensions=[],
    )
    with pytest.raises(ValueError, match="exact transcript quote"):
        validate_feedback_evidence(feedback, transcript)


def test_feedback_evidence_can_snap_punctuation_to_exact_transcript() -> None:
    transcript = [
        TranscriptSegment(
            start_seconds=0,
            end_seconds=3,
            text="项目目前按计划推进，但是存在风险。",
        )
    ]
    assert normalize_and_snap_evidence(
        "项目目前按计划推进, 但是存在风险",
        transcript,
    ) == "项目目前按计划推进，但是存在风险"


def test_feedback_evidence_does_not_snap_a_paraphrase() -> None:
    transcript = [TranscriptSegment(start_seconds=0, end_seconds=2, text="项目存在延期风险。")]
    assert normalize_and_snap_evidence("项目一定会延期", transcript) is None


def test_feedback_cannot_introduce_business_numbers() -> None:
    feedback = FeedbackPayload(
        summary="完成了进度说明。",
        completion={},
        strengths=[FeedbackItem(title="有结论", detail="先说明了进度。")],
        improvements=[
            FeedbackItem(
                title="具体化风险",
                detail="风险影响还不明确。",
                action="补充可能延迟3天的影响。",
                evidence=Evidence(start_seconds=0, quote="存在风险"),
            )
        ],
        next_practice="补充具体影响。",
        dimensions=[],
    )
    with pytest.raises(ValueError, match="unsupported numbers"):
        validate_no_new_numbers(feedback, {"transcript": "存在风险", "target_duration_seconds": 60})


def test_feedback_allows_new_practice_constraint_numbers() -> None:
    feedback = FeedbackPayload(
        summary="完成了观点表达。",
        completion={},
        strengths=[FeedbackItem(title="观点明确", detail="开头给出了观点。")],
        improvements=[
            FeedbackItem(
                title="压缩开场",
                detail="开场还可以更简洁。",
                action="下一遍用30秒说清楚，控制在1-2句。",
                evidence=Evidence(start_seconds=0, quote="表达观点"),
            )
        ],
        next_practice="用30秒完成练习，重复2遍。",
        dimensions=[],
    )
    validate_no_new_numbers(
        feedback,
        {"transcript": "表达观点", "target_duration_seconds": 60},
    )


def test_feedback_treats_integer_and_decimal_timestamps_as_the_same_number() -> None:
    feedback = FeedbackPayload(
        summary="完成了自我介绍。",
        completion={},
        strengths=[
            FeedbackItem(
                title="经历清楚",
                detail="在35秒说明了相关经历。",
                evidence=Evidence(start_seconds=35, quote="相关经历"),
            )
        ],
        improvements=[
            FeedbackItem(
                title="补充目标",
                detail="结尾可以更明确。",
                action="下一遍补充合作目标。",
                evidence=Evidence(start_seconds=75, quote="希望合作"),
            )
        ],
        next_practice="重新完成自我介绍。",
        dimensions=[],
    )
    validate_no_new_numbers(
        feedback,
        {
            "transcript": [
                {"start_seconds": 35.0, "text": "相关经历"},
                {"start_seconds": 75.0, "text": "希望合作"},
            ]
        },
    )

import json
import re
from collections import Counter
from decimal import Decimal
from typing import Any

from app.schemas.domain import FeedbackPayload, TranscriptSegment


FILLER_WORDS = ("嗯", "呃", "额", "那个", "然后", "就是")
NUMBER_PATTERN = re.compile(r"\d+(?:\.\d+)?")
PRACTICE_CONSTRAINT_SUFFIX = re.compile(
    r"^\s*(?:[-–—~～至到]\s*\d+(?:\.\d+)?\s*)?(?:秒|分钟|遍|次|句|条|点|部分|段)"
)
EVIDENCE_CHARACTER = re.compile(r"[\u4e00-\u9fffA-Za-z0-9]")


def extract_json_object(raw: str) -> dict[str, Any]:
    """Extract one JSON object while tolerating a Markdown code fence."""
    fenced = re.search(r"```(?:json)?\s*(\{.*?\})\s*```", raw, flags=re.DOTALL | re.IGNORECASE)
    candidate = fenced.group(1) if fenced else raw[raw.find("{") : raw.rfind("}") + 1]
    if not candidate or not candidate.startswith("{") or not candidate.endswith("}"):
        raise ValueError("model output did not contain a JSON object")
    payload = json.loads(candidate)
    if not isinstance(payload, dict):
        raise ValueError("model output must be a JSON object")
    return payload


def transcript_metrics(segments: list[TranscriptSegment], duration_seconds: float) -> dict[str, Any]:
    text = "".join(segment.text for segment in segments)
    spoken_characters = len(re.findall(r"[\u4e00-\u9fffA-Za-z0-9]", text))
    safe_duration = max(duration_seconds, 1.0)
    pauses = []
    for previous, current in zip(segments, segments[1:]):
        gap = round(max(0.0, current.start_seconds - previous.end_seconds), 2)
        if gap >= 0.8:
            pauses.append({"at_seconds": current.start_seconds, "duration_seconds": gap})
    counts = Counter({word: text.count(word) for word in FILLER_WORDS if text.count(word)})
    return {
        "duration_seconds": round(duration_seconds, 2),
        "spoken_characters": spoken_characters,
        "characters_per_minute": round(spoken_characters / safe_duration * 60),
        "filler_words": dict(counts),
        "long_pauses": pauses[:20],
    }


def normalize_and_snap_evidence(
    quote: str,
    transcript: list[TranscriptSegment],
) -> str | None:
    """Return the exact transcript span when only punctuation or spacing differs."""
    full_text = "".join(segment.text for segment in transcript)
    normalized_quote = "".join(
        character.lower() for character in quote if EVIDENCE_CHARACTER.fullmatch(character)
    )
    if not normalized_quote:
        return None

    normalized_source: list[str] = []
    source_indexes: list[int] = []
    for index, character in enumerate(full_text):
        if EVIDENCE_CHARACTER.fullmatch(character):
            normalized_source.append(character.lower())
            source_indexes.append(index)

    start = "".join(normalized_source).find(normalized_quote)
    if start < 0:
        return None
    end = start + len(normalized_quote) - 1
    return full_text[source_indexes[start] : source_indexes[end] + 1]


def validate_feedback_evidence(feedback: FeedbackPayload, transcript: list[TranscriptSegment]) -> None:
    full_text = "".join(segment.text for segment in transcript)
    for item in feedback.improvements:
        if not item.action or not item.evidence or not item.evidence.quote:
            raise ValueError("every improvement requires an action and transcript evidence")
    for item in [*feedback.strengths, *feedback.improvements]:
        if not item.evidence or not item.evidence.quote:
            continue
        if item.evidence.quote in full_text:
            continue
        snapped = normalize_and_snap_evidence(item.evidence.quote, transcript)
        if snapped is None:
            raise ValueError("feedback evidence must be an exact transcript quote")
        item.evidence.quote = snapped


def validate_no_new_numbers(feedback: FeedbackPayload, source_payload: dict[str, Any]) -> None:
    allowed = {
        Decimal(number)
        for number in NUMBER_PATTERN.findall(json.dumps(source_payload, ensure_ascii=False))
    }
    strict_text_fields = [feedback.summary]
    instruction_text_fields = [feedback.next_practice]
    for item in [*feedback.strengths, *feedback.improvements]:
        strict_text_fields.extend([item.title, item.detail])
        instruction_text_fields.append(item.action or "")
    for item in feedback.dimensions:
        strict_text_fields.append(item.note)
    for value in feedback.completion.values():
        if isinstance(value, str):
            strict_text_fields.append(value)
        elif isinstance(value, list):
            strict_text_fields.extend(str(item) for item in value)
    invented = {
        match.group()
        for text in strict_text_fields
        for match in NUMBER_PATTERN.finditer(text)
        if Decimal(match.group()) not in allowed
    }
    for text in instruction_text_fields:
        for match in NUMBER_PATTERN.finditer(text):
            if Decimal(match.group()) in allowed:
                continue
            if PRACTICE_CONSTRAINT_SUFFIX.match(text[match.end() :]):
                continue
            invented.add(match.group())
    if invented:
        raise ValueError(f"feedback introduced unsupported numbers: {sorted(invented)}")

import asyncio
import json
import math
import re
import subprocess
import threading
from collections import Counter
from decimal import Decimal
from pathlib import Path
from typing import Any

from pydantic import ValidationError

from app.core.config import Settings
from app.schemas.domain import FeedbackPayload, TranscriptSegment
from app.services.providers.base import AnalysisProvider, ProviderError, ProviderResult


PROMPT_PATH = Path(__file__).resolve().parents[1] / "prompts" / "feedback_v1.md"
FILLER_WORDS = ("嗯", "呃", "额", "那个", "然后", "就是")
NUMBER_PATTERN = re.compile(r"\d+(?:\.\d+)?")
PRACTICE_CONSTRAINT_SUFFIX = re.compile(
    r"^\s*(?:[-–—~～至到]\s*\d+(?:\.\d+)?\s*)?(?:秒|分钟|遍|次|句|条|点|部分|段)"
)


def extract_json_object(raw: str) -> dict[str, Any]:
    """Extract one JSON object without accepting surrounding model prose."""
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


def validate_feedback_evidence(feedback: FeedbackPayload, transcript: list[TranscriptSegment]) -> None:
    full_text = "".join(segment.text for segment in transcript)
    for item in feedback.improvements:
        if not item.action or not item.evidence or not item.evidence.quote:
            raise ValueError("every improvement requires an action and transcript evidence")
    for item in [*feedback.strengths, *feedback.improvements]:
        if item.evidence and item.evidence.quote and item.evidence.quote not in full_text:
            raise ValueError("feedback evidence must be an exact transcript quote")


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


class LocalMlxAnalysisProvider(AnalysisProvider):
    name = "local_mlx"
    _analysis_lock = threading.Lock()
    _model_lock = threading.Lock()
    _feedback_model: Any = None
    _feedback_tokenizer: Any = None
    _loaded_feedback_path: str | None = None

    def __init__(self, settings: Settings) -> None:
        self.settings = settings
        try:
            import huggingface_hub  # noqa: F401
            import imageio_ffmpeg  # noqa: F401
            import mlx.core  # noqa: F401
            import mlx_lm  # noqa: F401
            import mlx_whisper  # noqa: F401
            import numpy  # noqa: F401
            import opencc  # noqa: F401

            self.ready = True
        except (ImportError, OSError):
            self.ready = False

    async def analyze(self, audio_path: Path, context: dict[str, Any]) -> ProviderResult:
        if not self.ready:
            raise ProviderError(
                "LOCAL_PROVIDER_UNAVAILABLE",
                "本地分析组件不可用，请重新安装后端依赖后重试。",
            )
        try:
            return await asyncio.wait_for(
                asyncio.to_thread(self._analyze_sync, audio_path, context),
                timeout=self.settings.analysis_timeout_seconds,
            )
        except TimeoutError as exc:
            raise ProviderError("ANALYSIS_TIMEOUT", "本地分析超过时间限制，请重新提交。") from exc
        except ProviderError:
            raise
        except (OSError, RuntimeError, subprocess.SubprocessError) as exc:
            raise ProviderError("LOCAL_MODEL_FAILED", "本地模型运行失败，请确认模型已完整下载后重试。") from exc

    def _analyze_sync(self, audio_path: Path, context: dict[str, Any]) -> ProviderResult:
        with self._analysis_lock:
            return self._analyze_sync_serial(audio_path, context)

    def _analyze_sync_serial(self, audio_path: Path, context: dict[str, Any]) -> ProviderResult:
        self.settings.model_cache_dir.mkdir(parents=True, exist_ok=True)
        whisper_path = self._resolve_model(self.settings.whisper_model)
        feedback_path = self._resolve_model(self.settings.feedback_model)
        audio = self._decode_audio(audio_path)
        transcript = self._transcribe(audio, whisper_path)
        if not transcript:
            raise ProviderError("NO_SPEECH_DETECTED", "没有识别到清晰语音，请靠近麦克风重新录制。")

        metrics = transcript_metrics(
            transcript,
            float(context.get("recording_duration_seconds") or transcript[-1].end_seconds),
        )
        feedback = self._generate_feedback(feedback_path, context, transcript, metrics)
        return ProviderResult(
            transcript=transcript,
            feedback=feedback,
            provider=self.name,
            model=f"{self.settings.whisper_model} + {self.settings.feedback_model}",
        )

    def _resolve_model(self, repo_id: str) -> str:
        from huggingface_hub import snapshot_download
        from huggingface_hub.errors import LocalEntryNotFoundError

        try:
            return snapshot_download(
                repo_id=repo_id,
                cache_dir=self.settings.model_cache_dir,
                local_files_only=True,
            )
        except LocalEntryNotFoundError:
            return snapshot_download(repo_id=repo_id, cache_dir=self.settings.model_cache_dir)

    @staticmethod
    def _decode_audio(source: Path) -> Any:
        import imageio_ffmpeg
        import numpy as np

        command = [
            imageio_ffmpeg.get_ffmpeg_exe(),
            "-nostdin",
            "-hide_banner",
            "-loglevel",
            "error",
            "-y",
            "-i",
            str(source),
            "-ac",
            "1",
            "-ar",
            "16000",
            "-f",
            "f32le",
            "-acodec",
            "pcm_f32le",
            "pipe:1",
        ]
        completed = subprocess.run(command, check=True, capture_output=True, timeout=120)
        audio = np.frombuffer(completed.stdout, dtype=np.float32)
        if not audio.size:
            raise ProviderError("NO_AUDIO_DATA", "录音文件中没有可分析的音频数据。")
        return audio.copy()

    @staticmethod
    def _transcribe(audio: Any, model_path: str) -> list[TranscriptSegment]:
        import mlx_whisper
        from opencc import OpenCC

        result = mlx_whisper.transcribe(
            audio,
            path_or_hf_repo=model_path,
            language="zh",
            task="transcribe",
            word_timestamps=True,
            verbose=None,
        )
        to_simplified = OpenCC("t2s")
        transcript = []
        for item in result.get("segments", []):
            text = to_simplified.convert(str(item.get("text", "")).strip())
            if not text:
                continue
            avg_logprob = item.get("avg_logprob")
            confidence = None
            if isinstance(avg_logprob, (float, int)):
                confidence = round(min(1.0, max(0.0, math.exp(float(avg_logprob)))), 3)
            transcript.append(
                TranscriptSegment(
                    start_seconds=max(0.0, float(item.get("start", 0))),
                    end_seconds=max(0.0, float(item.get("end", 0))),
                    text=text,
                    confidence=confidence,
                )
            )
        return transcript

    def _generate_feedback(
        self,
        model_path: str,
        context: dict[str, Any],
        transcript: list[TranscriptSegment],
        metrics: dict[str, Any],
    ) -> FeedbackPayload:
        from mlx_lm import generate, load

        with self._model_lock:
            if self._loaded_feedback_path != model_path:
                self.__class__._feedback_model, self.__class__._feedback_tokenizer = load(model_path)
                self.__class__._loaded_feedback_path = model_path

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
                if attempt:
                    messages.append(
                        {
                            "role": "user",
                            "content": "上次输出未通过校验："
                            f"{last_error}。请修正后只输出严格符合 schema 的 JSON 对象。",
                        }
                    )
                prompt = self._feedback_tokenizer.apply_chat_template(
                    messages,
                    tokenize=False,
                    add_generation_prompt=True,
                )
                raw = generate(
                    self._feedback_model,
                    self._feedback_tokenizer,
                    prompt=prompt,
                    max_tokens=self.settings.feedback_max_tokens,
                    verbose=False,
                )
                try:
                    feedback = FeedbackPayload.model_validate(extract_json_object(raw))
                    feedback.completion["duration_seconds"] = metrics["duration_seconds"]
                    feedback.completion["target_duration_seconds"] = context.get("target_duration_seconds")
                    validate_feedback_evidence(feedback, transcript)
                    validate_no_new_numbers(feedback, input_payload)
                    return feedback
                except (ValueError, json.JSONDecodeError, ValidationError) as exc:
                    last_error = exc
                    messages.append({"role": "assistant", "content": raw})
            raise ProviderError("INVALID_MODEL_OUTPUT", "本地模型返回的反馈结构无效，请重新提交。") from last_error

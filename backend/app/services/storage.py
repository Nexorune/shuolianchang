import json
from pathlib import Path
from uuid import uuid4

from fastapi import UploadFile

from app.core.errors import AppError


ALLOWED_TYPES: dict[str, tuple[str, bytes | None]] = {
    "audio/webm": (".webm", b"\x1aE\xdf\xa3"),
    "video/webm": (".webm", b"\x1aE\xdf\xa3"),
    "audio/ogg": (".ogg", b"OggS"),
    "audio/mp4": (".m4a", None),
    "video/mp4": (".mp4", None),
    "audio/x-m4a": (".m4a", None),
}


def normalize_mime(value: str | None) -> str:
    return (value or "").split(";", 1)[0].strip().lower()


def validate_signature(mime_type: str, header: bytes) -> None:
    expected = ALLOWED_TYPES[mime_type][1]
    if expected and not header.startswith(expected):
        raise AppError("AUDIO_TYPE_MISMATCH", "录音文件内容与格式不一致。", 415)
    if mime_type in {"audio/mp4", "video/mp4", "audio/x-m4a"} and (len(header) < 12 or header[4:8] != b"ftyp"):
        raise AppError("AUDIO_TYPE_MISMATCH", "录音文件内容与格式不一致。", 415)


def parse_metrics(raw: str) -> dict[str, object]:
    try:
        value = json.loads(raw or "{}")
    except json.JSONDecodeError as exc:
        raise AppError("METRICS_INVALID", "录音指标格式无效。", 422) from exc
    if not isinstance(value, dict):
        raise AppError("METRICS_INVALID", "录音指标格式无效。", 422)
    frames = value.get("volumeFrames", [])
    if not isinstance(frames, list) or len(frames) > 3600:
        raise AppError("METRICS_INVALID", "录音指标数量超出限制。", 422)
    cleaned_frames: list[float] = []
    for frame in frames:
        if not isinstance(frame, (int, float)) or frame < 0 or frame > 1:
            raise AppError("METRICS_INVALID", "录音指标包含无效值。", 422)
        cleaned_frames.append(round(float(frame), 4))
    return {"volumeFrames": cleaned_frames, "sampleIntervalMs": 1000}


async def save_upload(upload: UploadFile, recordings_dir: Path, max_bytes: int) -> tuple[str, str, int]:
    mime_type = normalize_mime(upload.content_type)
    if mime_type not in ALLOWED_TYPES:
        raise AppError("AUDIO_TYPE_UNSUPPORTED", "仅支持 WebM、MP4/M4A 或 Ogg 录音。", 415)

    header = await upload.read(16)
    validate_signature(mime_type, header)
    await upload.seek(0)

    recordings_dir.mkdir(parents=True, exist_ok=True)
    extension = ALLOWED_TYPES[mime_type][0]
    filename = f"{uuid4()}{extension}"
    final_path = recordings_dir / filename
    temporary_path = recordings_dir / f".{filename}.part"
    total = 0
    try:
        with temporary_path.open("wb") as target:
            while chunk := await upload.read(1024 * 1024):
                total += len(chunk)
                if total > max_bytes:
                    raise AppError("AUDIO_TOO_LARGE", "录音文件超过 100 MB 限制。", 413)
                target.write(chunk)
        if total < 16:
            raise AppError("AUDIO_EMPTY", "录音文件为空或不完整。", 422)
        temporary_path.replace(final_path)
    except Exception:
        temporary_path.unlink(missing_ok=True)
        final_path.unlink(missing_ok=True)
        raise
    finally:
        await upload.close()
    return filename, mime_type, total


def delete_recording(data_dir: Path, relative_path: str | None) -> None:
    if not relative_path:
        return
    recordings_dir = (data_dir / "recordings").resolve()
    candidate = (recordings_dir / relative_path).resolve()
    if candidate.parent != recordings_dir:
        raise AppError("AUDIO_PATH_INVALID", "录音路径无效。", 500)
    candidate.unlink(missing_ok=True)

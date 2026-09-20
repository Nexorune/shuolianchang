from uuid import UUID

from fastapi import Header

from app.core.errors import AppError


def require_client_id(x_client_id: str | None = Header(default=None, alias="X-Client-Id")) -> str:
    if not x_client_id:
        raise AppError("CLIENT_ID_REQUIRED", "缺少本机身份标识。", 401)
    try:
        return str(UUID(x_client_id))
    except ValueError as exc:
        raise AppError("CLIENT_ID_INVALID", "本机身份标识无效。", 400) from exc

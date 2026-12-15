from __future__ import annotations

import hmac
import os

from fastapi import Header, HTTPException, status


def expected_token() -> str:
    """backend(LMS)と共有する秘密の文字列。環境変数 AI_SERVER_TOKEN から読む。"""
    return os.environ.get("AI_SERVER_TOKEN", "").strip()


def require_token(authorization: str | None = Header(default=None)) -> None:
    """全ルート共通の認証。Authorization: Bearer <トークン> が一致しない要求は 401 で拒否する。"""
    expected = expected_token()
    supplied = ""
    if authorization and authorization.lower().startswith("bearer "):
        supplied = authorization[7:].strip()
    # 未設定のときは、空文字どうしが一致して通ってしまわないよう、必ず拒否する
    if not expected or not hmac.compare_digest(supplied.encode("utf-8"), expected.encode("utf-8")):
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Unauthorized",
            headers={"WWW-Authenticate": "Bearer"},
        )
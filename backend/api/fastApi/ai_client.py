from __future__ import annotations

import logging
from typing import Any
from urllib.parse import quote

import httpx

from api.core.config import settings

logger = logging.getLogger(__name__)

_warned_no_token = False


class AIServerError(RuntimeError):
    """AIサーバーへのリクエストに失敗した場合の例外。
    status_code: AIサーバーが返した HTTP の状態(接続できなかったときは None)。
    detail: AIサーバーが返した、学生に見せてよい文(409・429 のときだけ入れる)"""

    def __init__(self, message: str, status_code: int | None = None, detail: str | None = None) -> None:
        super().__init__(message)
        self.status_code = status_code
        self.detail = detail


class AIClient:
    """AIサーバー（FastAPI）へのHTTPクライアント。AIサーバーへの通信は、すべてここを通す"""

    def __init__(self) -> None:
        global _warned_no_token
        self.base_url = settings.AI_SERVER_URL.rstrip("/")
        self.timeout = 300.0
        # LMSからの呼び出しだけをAIサーバーに受け付けさせるための共有トークン。
        # AIサーバー側にも同じ値を設定し、一致しない要求を拒否させる。
        self._token = getattr(settings, "AI_SERVER_TOKEN", "") or ""
        if not self._token and not _warned_no_token:
            logger.warning("AI_SERVER_TOKEN が未設定です。AIサーバーへの要求に認証が付きません。")
            _warned_no_token = True

    def _headers(self) -> dict[str, str]:
        return {"Authorization": f"Bearer {self._token}"} if self._token else {}

    async def upload_note(
        self,
        file_content: bytes,
        filename: str,
        content_type: str,
    ) -> dict[str, Any]:
        """ノート画像をAIサーバーにアップロードする"""
        async with httpx.AsyncClient(timeout=self.timeout) as client:
            try:
                response = await client.post(
                    f"{self.base_url}/api/files",
                    files={"file": (filename, file_content, content_type)},
                    headers=self._headers(),
                )
            except httpx.HTTPError as exc:
                raise AIServerError(f"AIサーバーへの接続に失敗しました: {exc}") from exc

        if response.status_code != 201:
            raise AIServerError(
                f"アップロードに失敗しました (status {response.status_code})"
            )
        return response.json()

    async def digitalize_note(
        self,
        upload_id: str,
        available_unit_tags: list[str] | None = None,
        timeout: float | None = None,
    ) -> Any:
        """アップロードしたノートをデジタル化・フィードバック生成する(ページごとの結果の一覧が返る)。
        timeout: 裏の処理(処理待ちの列)から呼ぶときは、画面の通信がないので長めにできる"""
        async with httpx.AsyncClient(timeout=timeout or self.timeout) as client:
            try:
                response = await client.post(
                    f"{self.base_url}/api/files/{upload_id}/digitalize",
                    json={
                        "target_format": "layout",
                        "available_unit_tags": available_unit_tags or [],
                    },
                    headers=self._headers(),
                )
            except httpx.HTTPError as exc:
                # 接続できない・時間切れ(status_code=None)。処理待ちの列は、あとでやり直す
                raise AIServerError(f"AIサーバーへの接続に失敗しました: {exc}") from exc

        if response.status_code != 200:
            # 409(そのノートは処理中)・429(別のノートを処理中)などを、呼び出し側が見分けられるように渡す
            raise AIServerError(
                f"デジタル化に失敗しました (status {response.status_code})",
                status_code=response.status_code,
            )
        return response.json()

    async def ai_health(self) -> dict[str, Any]:
        """AIサーバーの中の VLM(vLLM) と Ollama が動いているか。数秒で答える。
        AIサーバー自体に届かないときも、止まっている扱い(ok=False)にする"""
        async with httpx.AsyncClient(timeout=10.0) as client:
            try:
                response = await client.get(f"{self.base_url}/api/files/ai-health", headers=self._headers())
            except httpx.HTTPError:
                return {"ok": False, "server": False}
        if response.status_code != 200:
            return {"ok": False, "server": True}
        try:
            data = response.json()
        except ValueError:
            return {"ok": False, "server": True}
        return {**data, "server": True, "ok": bool(data.get("ok"))}

    async def update_document(self, document_id: str, blocks: list) -> None:
        """編集後のblocksをAIサーバーに保存する"""
        async with httpx.AsyncClient(timeout=self.timeout) as client:
            try:
                response = await client.patch(
                    f"{self.base_url}/api/documents/{document_id}/blocks",
                    json={"blocks": blocks},
                    headers=self._headers(),
                )
            except httpx.HTTPError as exc:
                raise AIServerError(f"AIサーバーへの接続に失敗しました: {exc}") from exc
        if response.status_code not in (200, 204):
            raise AIServerError(f"保存に失敗しました (status {response.status_code})")

    async def re_evaluate_document(self, document_id: str, blocks: list) -> dict:
        """編集後のblocksをもとに再評価を実行する"""
        async with httpx.AsyncClient(timeout=self.timeout) as client:
            try:
                response = await client.post(
                    f"{self.base_url}/api/documents/{document_id}/re-evaluate",
                    json={"blocks": blocks},
                    headers=self._headers(),
                )
            except httpx.HTTPError as exc:
                raise AIServerError(f"AIサーバーへの接続に失敗しました: {exc}") from exc
        if response.status_code != 200:
            detail = None
            if response.status_code in (409, 413, 422, 429):   # 採点中の変更・長すぎる・採点できない式・混雑。理由をそのまま学生に伝えられる
                try:
                    detail = response.json().get("detail")
                except Exception:
                    detail = None
            raise AIServerError(f"再評価に失敗しました (status {response.status_code})",
                                status_code=response.status_code,
                                detail=detail if isinstance(detail, str) else None)
        return response.json()

    async def fetch_binary(self, path: str) -> tuple[bytes, str] | None:
        """AIサーバーの画像などを取得する。見つからなければ None、通信や認証の失敗は AIServerError"""
        async with httpx.AsyncClient(timeout=30.0) as client:
            try:
                response = await client.get(f"{self.base_url}{path}", headers=self._headers())
            except httpx.HTTPError as exc:
                raise AIServerError(f"AIサーバーへの接続に失敗しました: {exc}") from exc
        if response.status_code == 404:
            return None
        if response.status_code != 200:
            raise AIServerError(f"取得に失敗しました (status {response.status_code})")
        return response.content, response.headers.get("content-type", "image/png")

    async def _delete(self, path: str) -> None:
        """AIサーバーのデータを削除する。すでに無い(404)ときは、成功として扱う"""
        async with httpx.AsyncClient(timeout=30.0) as client:
            try:
                response = await client.delete(f"{self.base_url}{path}", headers=self._headers())
            except httpx.HTTPError as exc:
                raise AIServerError(f"AIサーバーへの接続に失敗しました: {exc}") from exc
        if response.status_code not in (200, 204, 404):
            raise AIServerError(f"削除に失敗しました (status {response.status_code})", status_code=response.status_code)

    async def delete_note_data(self, document_id: str | None, upload_id: str | None,
                               cascade: bool = False) -> None:
        """ノート1件分のデータ(解析結果・保存画像・元のファイル)を、AIサーバーから削除する。
        順序は、先にドキュメント、次にアップロード。アップロードにドキュメントが残っていると、
        AIサーバーは削除ではなく「保管扱い」にしてしまうため。どちらも、すでに無ければ成功として扱う。
        cascade=True は、アップロードから作られた文書も、まとめて消す(どの記録からも使われていないときだけ使う。
        取り消し・列に入れられなかったときなど。変換の途中で止まって、文書だけ残っていることがある)"""
        if document_id:
            await self._delete(f"/api/documents/{quote(document_id, safe='')}")
        if upload_id:
            await self._delete(f"/api/files/{quote(upload_id, safe='')}" + ("?cascade=true" if cascade else ""))


def get_ai_client() -> AIClient:
    return AIClient()
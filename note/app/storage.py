from __future__ import annotations

import fcntl
import json
import os
import re
import shutil
import tempfile
import threading
from contextlib import contextmanager
from pathlib import Path
from typing import Iterable, Iterator

from fastapi import UploadFile

from .config import settings


# 文書ごとのロック(document_lock)。同じプロセスのスレッドどうしで使う
_THREAD_LOCKS: dict[str, threading.Lock] = {}
_LOCKS_GUARD = threading.Lock()


class StorageManager:
    def __init__(self, root: str) -> None:
        self.root = Path(root).resolve()
        self.uploads_dir = self.root / "uploads"
        self.documents_dir = self.root / "documents"
        self.logs_dir = self.root / "logs"
        self.uploads_dir.mkdir(parents=True, exist_ok=True)
        self.documents_dir.mkdir(parents=True, exist_ok=True)
        self.logs_dir.mkdir(parents=True, exist_ok=True)

    def save_upload(self, file_id: str, file: UploadFile) -> Path:
        safe_name = self._sanitize_filename(file.filename or "upload")
        target_path = self.uploads_dir / f"{file_id}_{safe_name}"
        with target_path.open("wb") as buffer:
            shutil.copyfileobj(file.file, buffer)
        return target_path

    def delete_upload(self, stored_name: str) -> None:
        path = self.uploads_dir / stored_name
        if path.exists():
            path.unlink()

    def get_upload_path(self, stored_name: str) -> Path:
        return self.uploads_dir / stored_name

    def save_document(self, doc_id: str, format_: str, content: str) -> Path:
        if format_ == "markdown":
            suffix = "md"
        elif format_ == "latex":
            suffix = "tex"
        elif format_ == "layout":
            suffix = "json"
        else:
            raise ValueError(f"Unsupported document format: {format_}")
        filename = f"{doc_id}.{suffix}"
        target_path = self.documents_dir / filename
        self._write_atomic(target_path, content)
        return target_path

    @staticmethod
    def _write_atomic(target_path: Path, content: str) -> None:
        """一時ファイルに書いてから、os.replace で一度に置き換える。
        書いている途中に読まれたり、同時に書かれたりしても、壊れた JSON が残らない
        (読む側は、古い内容か新しい内容のどちらかを必ず受け取る)"""
        fd, tmp = tempfile.mkstemp(dir=target_path.parent, prefix=f".{target_path.name}.", suffix=".tmp")
        try:
            with os.fdopen(fd, "w", encoding="utf-8") as f:
                f.write(content)
                f.flush()
                os.fsync(f.fileno())
            os.replace(tmp, target_path)
        except BaseException:
            try:
                os.unlink(tmp)
            except OSError:
                pass
            raise

    @contextmanager
    def document_lock(self, doc_id: str) -> Iterator[None]:
        """文書ごとのロック。「読む → 直す → 書く」をこの中で行うと、同じ文書への保存が重ならない
        (別タブからの保存と再評価が重なって、片方の変更が消えるのを防ぐ)。
        同じプロセスのスレッドどうしは threading.Lock、別プロセスどうしは flock で順番にする"""
        key = re.sub(r"[^A-Za-z0-9_-]", "_", str(doc_id))[:100]
        with _LOCKS_GUARD:
            tlock = _THREAD_LOCKS.setdefault(key, threading.Lock())
        with tlock:
            path = self.documents_dir / f".{key}.lock"
            fd = os.open(path, os.O_CREAT | os.O_RDWR, 0o600)
            try:
                fcntl.flock(fd, fcntl.LOCK_EX)
                yield
            finally:
                try:
                    fcntl.flock(fd, fcntl.LOCK_UN)
                finally:
                    os.close(fd)

    def delete_document_lock(self, doc_id: str) -> None:
        """文書を消したあと、その文書のロックのファイル(.{id}.lock)と、メモリ上のロックも消す
        (残すと、消した文書の数だけ、ファイルが増え続ける)。document_lock の中で呼ぶ"""
        key = re.sub(r"[^A-Za-z0-9_-]", "_", str(doc_id))[:100]
        try:
            (self.documents_dir / f".{key}.lock").unlink()
        except FileNotFoundError:
            pass
        with _LOCKS_GUARD:
            _THREAD_LOCKS.pop(key, None)

    def save_document_source(self, doc_id: str, upload_path: Path, original_name: str) -> Path:
        suffix = Path(original_name).suffix or upload_path.suffix
        filename = f"{doc_id}_source{suffix}"
        target_path = self.documents_dir / filename
        shutil.copyfile(upload_path, target_path)
        return target_path

    def load_document(self, stored_name: str) -> str:
        path = self.documents_dir / stored_name
        return path.read_text(encoding="utf-8")

    def delete_document(self, stored_name: str) -> None:
        path = self.documents_dir / stored_name
        if path.exists():
            path.unlink()

    def delete_document_source(self, stored_name: str | None) -> None:
        if not stored_name:
            return
        path = self.documents_dir / stored_name
        if path.exists():
            path.unlink()

    def save_layout_image(self, doc_id: str, page_index: int, data: bytes) -> Path:
        filename = f"{doc_id}_layout_{page_index:03d}.png"
        target_path = self.documents_dir / filename
        target_path.write_bytes(data)
        return target_path

    def save_visual_crop(self, doc_id: str, visual_index: int, data: bytes) -> Path:
        filename = f"{doc_id}_visual_{visual_index:03d}.png"
        target_path = self.documents_dir / filename
        target_path.write_bytes(data)
        return target_path

    def layout_image_path(self, stored_name: str) -> Path:
        return self.documents_dir / stored_name

    def delete_layout_assets(self, doc_id: str) -> None:
        # ページ全体の画像(_layout_)と、図・グラフの切り抜き(_visual_)の両方を消す
        for kind in ("layout", "visual"):
            for path in self.documents_dir.glob(f"{doc_id}_{kind}_*"):
                try:
                    path.unlink()
                except FileNotFoundError:
                    continue

    def list_upload_files(self) -> Iterable[Path]:
        return self.uploads_dir.glob("*")

    def append_log(self, filename: str, entry: dict) -> None:
        target = self.logs_dir / filename
        with target.open("a", encoding="utf-8") as handle:
            handle.write(json.dumps(entry, ensure_ascii=False) + "\n")

    def _sanitize_filename(self, name: str) -> str:
        base = Path(name).name
        return re.sub(r"[^A-Za-z0-9._-]", "_", base)


storage_manager = StorageManager(settings.storage_root)
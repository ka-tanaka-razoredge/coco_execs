"""ユーザーの確認を待っている操作 (DAZ のシーン変更、shell のコマンドなど) の入れ物。

期限付きで、1 回だけ取り出せる (同じ確認で 2 回実行しないため)。
"""

import threading
import time
import uuid

PENDING_CONFIRMATION_TTL_SECONDS = 15 * 60


class PendingConfirmations:
    """Operations waiting for the user's approval, kept in memory."""

    def __init__(self, ttl_seconds: float = PENDING_CONFIRMATION_TTL_SECONDS):
        self._ttl = ttl_seconds
        self._items: dict[str, dict] = {}
        self._lock = threading.Lock()

    def add(self, item: dict) -> str:
        item_id = uuid.uuid4().hex
        with self._lock:
            self._purge()
            self._items[item_id] = {**item, "created_at": time.time()}
        return item_id

    def pop(self, item_id: str) -> dict | None:
        """Remove and return the item, so it can be run at most once."""
        with self._lock:
            self._purge()
            return self._items.pop(item_id, None)

    def _purge(self) -> None:
        now = time.time()
        for key in [k for k, v in self._items.items() if now - v["created_at"] > self._ttl]:
            del self._items[key]

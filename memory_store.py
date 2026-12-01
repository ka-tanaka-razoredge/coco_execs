"""/store コマンド: 入力を knowledge/memory.md の先頭に差し込む (仕様: documents/specifications/00000100.md)。

memory.md は新しい記録が先頭に来る。1 件ごとに `## <タイムスタンプ>` の見出しで始まる。
サイズが上限を超えたら、末尾 (古い記録) から記録単位で削除する。
先頭への差し込みのため、保存のたびにファイル全体を書き直す。
"""

import os
import re
import threading
from datetime import datetime
from pathlib import Path

STORE_COMMAND = re.compile(r"^/store:?(?:\s+|$)(.*)$", re.DOTALL)
STORE_MAX_BYTES = int(os.environ.get("STORE_MAX_BYTES", str(512 * 1024 * 1024)))
STORE_USAGE = "使い方: /store <記録する内容>"

# 記録の見出し。直前の改行も含めて探し、本文中の文字列を見出しと誤認しにくくする
_ENTRY_HEADING = re.compile(rb"\n## \d{4}-\d{2}-\d{2}T\d{2}:\d{2}:\d{2}")
_HEADING_LENGTH = 23  # "\n## YYYY-MM-DDTHH:MM:SS"
_COPY_CHUNK = 1024 * 1024
_lock = threading.Lock()


def parse_store_command(query: str) -> str | None:
    """`/store <内容>` の内容を返す。/store コマンドでなければ None。"""
    match = STORE_COMMAND.match(query.strip())
    if match is None:
        return None
    return match.group(1).strip()


def prepend_memory(path: Path, content: str, max_bytes: int = STORE_MAX_BYTES) -> None:
    timestamp = datetime.now().isoformat(timespec="seconds")
    entry = f"## {timestamp}\n{content}\n\n".encode("utf-8")
    with _lock:
        path.parent.mkdir(parents=True, exist_ok=True)
        old_size = path.stat().st_size if path.exists() else 0
        # 新しい記録は上限を超えても残す。古い記録は収まる分だけ残す
        keep = old_size
        if len(entry) + old_size > max_bytes:
            keep = _last_entry_start_at_or_before(path, max(max_bytes - len(entry), 0))

        temp_path = path.with_name(path.name + ".tmp")
        with temp_path.open("wb") as destination:
            destination.write(entry)
            if keep > 0:
                with path.open("rb") as source:
                    remaining = keep
                    while remaining > 0 and (chunk := source.read(min(_COPY_CHUNK, remaining))):
                        destination.write(chunk)
                        remaining -= len(chunk)
        os.replace(temp_path, path)


def _last_entry_start_at_or_before(path: Path, limit: int) -> int:
    """limit 以下で最後に始まる記録の位置。先頭の記録しかなければ 0。

    その位置で切れば、limit バイト以内に記録単位で収まる。
    """
    with path.open("rb") as memory_file:
        end = limit + _HEADING_LENGTH
        while end > 0:
            start = max(end - _COPY_CHUNK, 0)
            memory_file.seek(start)
            data = memory_file.read(end - start)
            starts = [
                start + match.start() + 1  # 改行の次の位置が見出しの先頭
                for match in _ENTRY_HEADING.finditer(data)
            ]
            starts = [position for position in starts if position <= limit]
            if starts:
                return starts[-1]
            # 見出しがチャンクの境目にまたがっても見つかるよう、少し重ねて戻る
            end = start + _HEADING_LENGTH if start > 0 else 0
    return 0

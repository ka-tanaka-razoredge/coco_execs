"""変換例を、入力との embedding の類似度で並べる。

embedding は ~/chroma/embedding_server_for_coco.py (OpenAI 互換の POST /v1/embeddings、BGE-M3) に任せる。
変換例の embedding はインデックスのファイル (indexes/examples.embeddings.json) に保存しておく。
インデックスは手で作り直す (build_example_index.py)。リクエストのときに作り直すことはしない。

リクエストのときに embedding するのは入力1件だけ。次のときは並べ替えをあきらめて None を返す
(呼び出し側はファイル名の順のまま使う。Hideko の生成は止めない):
インデックスがない・読めない、モデルがインデックスと違う、embedding サーバに届かない。
インデックスにない例や、inputs を変えたのにインデックスが古いままの例は、類似度を付けられないので
並べた例の後ろに元の順で回し、作り直しを促す警告を出す。

inputs に言い方 (同じ出力になる言い方) が複数ある例は、言い方ごとに embedding を持つ。
その例の類似度は、今回の入力にいちばん近い言い方の類似度。会話にはその言い方を入れる。

インデックスの形:
    {"model": "bge-m3",
     "items": [{"id": "10-inheritance", "inputs": [{"sha256": "...", "embedding": [...]}, ...]}, ...]}
"""

import hashlib
import json
import logging
import math
import os
from pathlib import Path

import requests


logger = logging.getLogger(__name__)

INDEX_FILE = Path(__file__).resolve().parent.parent / "indexes" / "examples.embeddings.json"
DEFAULT_EMBEDDING_URL = "http://127.0.0.1:8840/v1/embeddings"
DEFAULT_EMBEDDING_MODEL = "bge-m3"
# 入力1件なら実機で約 0.5 秒。サーバが落ちているときに生成を長く待たせない
DEFAULT_EMBEDDING_TIMEOUT_SECONDS = 5.0


def _embedding_model() -> str:
    return os.environ.get("HIDEKO_EMBEDDING_MODEL") or DEFAULT_EMBEDDING_MODEL


def input_hash(text: str) -> str:
    return hashlib.sha256(text.encode("utf-8")).hexdigest()


def _normalize(vector: list[float]) -> list[float]:
    norm = math.sqrt(sum(x * x for x in vector))
    return [x / norm for x in vector] if norm else vector


def embed(texts: list[str], timeout: float | None = None) -> list[list[float]]:
    """texts の embedding (L2 正規化済み) を返す。失敗したら RuntimeError。"""
    url = os.environ.get("HIDEKO_EMBEDDING_URL") or DEFAULT_EMBEDDING_URL
    if timeout is None:
        timeout = float(os.environ.get("HIDEKO_EMBEDDING_TIMEOUT") or DEFAULT_EMBEDDING_TIMEOUT_SECONDS)
    try:
        response = requests.post(url, json={"model": _embedding_model(), "input": texts}, timeout=timeout)
        response.raise_for_status()
        data = sorted(response.json()["data"], key=lambda item: item["index"])
        vectors = [[float(x) for x in item["embedding"]] for item in data]
    except (requests.RequestException, ValueError, KeyError, TypeError) as error:
        raise RuntimeError(f"Hideko embedding request failed: {error}") from error
    if len(vectors) != len(texts):
        raise RuntimeError(f"Hideko embedding returned {len(vectors)} vectors for {len(texts)} texts")
    # サーバ側で正規化済みだが、別のサーバに替えても内積がコサイン類似度になるように
    return [_normalize(vector) for vector in vectors]


def build_index(examples: list[dict], path: Path | None = None) -> dict:
    """examples の言い方 (inputs) をすべて embedding してインデックスのファイルに保存し、その中身を返す。"""
    path = path or INDEX_FILE
    texts = [text for example in examples for text in example["inputs"]]
    # 作り直しはまとめて送る。初回はモデルの準備で数秒かかることがあるので長めに待つ
    vectors = iter(embed(texts, timeout=120) if texts else [])
    index = {
        "model": _embedding_model(),
        "items": [
            {
                "id": example["id"],
                "inputs": [{"sha256": input_hash(text), "embedding": next(vectors)} for text in example["inputs"]],
            }
            for example in examples
        ],
    }
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(index, ensure_ascii=False) + "\n", encoding="utf-8")
    return index


def load_index(path: Path | None = None) -> dict | None:
    path = path or INDEX_FILE
    if not path.is_file():
        return None
    try:
        index = json.loads(path.read_text(encoding="utf-8"))
        if not isinstance(index.get("items"), list):
            raise ValueError("items is not a list")
    except (OSError, ValueError, AttributeError) as error:
        logger.warning("Ignoring unreadable Hideko example index %s: %s", path, error)
        return None
    return index


def rank_examples(text: str, examples: list[dict], path: Path | None = None) -> list[dict] | None:
    """examples を text との類似度が高い順に並べて返す。並べられないときは None。

    並べた例は、input を text にいちばん近い言い方にした写しで返す(元の dict は変えない)。
    """
    index = load_index(path)
    if index is None:
        return None
    if index.get("model") != _embedding_model():
        logger.warning(
            "Hideko example index was built with %s, not %s; rebuild it (build_example_index.py).",
            index.get("model"), _embedding_model(),
        )
        return None
    try:
        [query] = embed([text])
    except RuntimeError as error:
        logger.warning("Hideko examples are not ranked: %s", error)
        return None

    items = {item.get("id"): item for item in index["items"] if isinstance(item, dict)}
    scored = []
    unindexed = []
    for example in examples:
        item = items.get(example["id"])
        stored = {
            entry.get("sha256"): entry.get("embedding")
            for entry in (item.get("inputs") if item is not None and isinstance(item.get("inputs"), list) else [])
            if isinstance(entry, dict)
        }
        vectors = [stored.get(input_hash(text)) for text in example["inputs"]]
        if not all(isinstance(vector, list) for vector in vectors):
            # 言い方を1つでも足したり変えたりしたら、その例は作り直すまで並べない
            unindexed.append(example)
            continue
        score, text = max(
            ((sum(q * e for q, e in zip(query, vector)), text) for vector, text in zip(vectors, example["inputs"])),
            key=lambda pair: pair[0],
        )
        scored.append((score, {**example, "input": text}))
    if unindexed:
        logger.warning(
            "Hideko examples missing from the index or changed since it was built: %s; "
            "rebuild it (build_example_index.py).",
            ", ".join(example["id"] for example in unindexed),
        )
    # sort は安定なので、同点はファイル名の順のまま
    scored.sort(key=lambda pair: pair[0], reverse=True)
    logger.debug("Hideko example similarity: %s", [(e["id"], round(s, 3)) for s, e in scored])
    return [example for _, example in scored] + unindexed

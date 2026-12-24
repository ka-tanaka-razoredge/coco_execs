"""Hideko: 自然言語から domestic JSON (Tank に載せる disc の配列) を生成する。

LocalAI / LLM とのやり取り (会話の組み立て、呼び出し、不正な出力のときの再生成) はこのファイルに集める。
LLM に触れない処理 (設定の読み込み、JSON の取り出し、HTML の除去、disc の正規化) は helpers/ にある。

流れ: 会話を組み立てる (system prompt + 変換例 + 入力。変換例は pinned のものと、入力に embedding が近いもの) → LocalAI で生成 → JSON を取り出す
(失敗したら1回だけ再生成) → 後処理 (Foundation 1つに包む、Sail/Disc のペアの位置をそろえる、
identifier の振り直し、数値の正規化、危険な HTML の除去)。
何を作るか (create・空の入力なら default SailingShip など) は、プロンプトと変換例で LLM に任せる。
入力が空 (None・空文字) のときは「指定なし」を LLM に送る。
入力に without_sb があるときは、LLM が返した {"discs": [disc]} の [] を外して disc 1つで返す (Foundation で包まない)。
"""

import json
import logging
import os
import re

import requests

from .helpers.configuration_loader import build_system_prompt, load_examples
from .helpers.disc_normalizer import normalize_discs, normalize_without_sb
from .helpers.example_index import rank_examples
from .helpers.json_extractor import parse_discs


logger = logging.getLogger(__name__)

DEFAULT_LOCALAI_URL = "http://localhost:8823/v1/chat/completions"
DEFAULT_MODEL = "llama31"
# 指定しないと入力によっては生成が止まらず、タイムアウトまで返らない(実機で確認)
DEFAULT_MAX_TOKENS = 2000
REQUEST_TIMEOUT_SECONDS = 120
DEFAULT_PROMPT_CHAR_LIMIT = 16000
# 入力が空のとき LLM に送る言葉。空のまま送ると LLM (llama31) は default SailingShip を返せなかった(実機で確認)
EMPTY_INPUT_TEXT = "指定なし"
# 仕様: without_sb なら配列にせず disc 1つで返す(大文字小文字は問わない)
WITHOUT_SB = re.compile(r"\bwithout_sb\b", re.IGNORECASE)

TOOL_SPEC = {
    "type": "function",
    "function": {
        "name": "hideko",
        "description": (
            "Convert a natural-language description into domestic JSON: the disc array that a "
            "SailingShip (Tank) renders. Returns the disc array, or a single disc object when "
            "the text says 'without_sb'. Pass the user's request text "
            "as-is; do not write JSON yourself."
        ),
        "parameters": {
            "type": "object",
            "properties": {
                "text": {
                    "type": "string",
                    "description": "The user's natural-language description of the SailingShip to create.",
                }
            },
            "required": ["text"],
        },
    },
}


# ---------- LLM に送る会話 ----------

def build_messages(text: str, char_limit: int | None = None) -> list[dict]:
    """system prompt、変換例(user / assistant の会話)、ユーザーの入力の順に並べる。

    変換例は文字数の上限に収まる分だけ入れる。
    1. pinned の例: 入力が何でも入れる(ファイル名の順。収まらないものは飛ばす)
    2. ほかの例: 入力との embedding の類似度が高い順に、収まらなくなるまで入れる。
       会話の中では、いちばん近い例を最後(ユーザーの入力の直前)に置く。
       inputs に言い方が複数ある例は、入力にいちばん近い言い方を1つだけ会話に入れる(文字数もその言い方で数える)。
       類似度で並べられないとき(インデックスがない、embedding サーバに届かないなど)はファイル名の順。
    """
    if char_limit is None:
        char_limit = int(os.environ.get("HIDEKO_PROMPT_CHAR_LIMIT") or DEFAULT_PROMPT_CHAR_LIMIT)

    system_prompt = build_system_prompt()
    used = len(system_prompt) + len(text)
    if used > char_limit:
        logger.warning("Hideko prompt is %d chars (limit %d); examples are skipped.", used, char_limit)

    examples = load_examples()
    ranked = rank_examples(text, [example for example in examples if not example["pinned"]])
    others = ranked if ranked is not None else [example for example in examples if not example["pinned"]]

    def cost(example: dict) -> int:
        return len(example["input"]) + len(json.dumps(example["output"], ensure_ascii=False))

    pinned = []
    for example in examples:
        if example["pinned"] and used + cost(example) <= char_limit:
            used += cost(example)
            pinned.append(example)
    chosen = []
    for example in others:
        if used + cost(example) > char_limit:
            break
        used += cost(example)
        chosen.append(example)
    if ranked is not None:
        chosen.reverse()
    logger.info("Hideko examples: %s", [example["id"] for example in pinned + chosen])

    messages = [{"role": "system", "content": system_prompt}]
    for example in pinned + chosen:
        messages += [
            {"role": "user", "content": example["input"]},
            {"role": "assistant", "content": json.dumps(example["output"], ensure_ascii=False)},
        ]
    messages.append({"role": "user", "content": text})
    return messages


# ---------- LocalAI の呼び出し ----------

def call_llm(messages: list[dict]) -> str:
    """messages を送り、アシスタントの応答本文を返す。失敗したら RuntimeError。"""
    url = os.environ.get("LOCALAI_URL") or DEFAULT_LOCALAI_URL
    payload = {
        "model": os.environ.get("HIDEKO_MODEL") or DEFAULT_MODEL,
        "messages": messages,
        # json_object はトップレベルがオブジェクトなので、{"discs": [...]} で包ませる
        "response_format": {"type": "json_object"},
        "temperature": 0.2,
        "max_tokens": int(os.environ.get("HIDEKO_MAX_TOKENS") or DEFAULT_MAX_TOKENS),
    }
    try:
        response = requests.post(url, json=payload, timeout=REQUEST_TIMEOUT_SECONDS)
        response.raise_for_status()
        return response.json()["choices"][0]["message"]["content"] or ""
    except (requests.RequestException, ValueError, KeyError, IndexError, TypeError) as error:
        raise RuntimeError(f"Hideko LLM request failed: {error}") from error


# ---------- やり取り(不正な出力なら1回だけ再生成) ----------

def _generate_raw_discs(text: str) -> list | dict:
    messages = build_messages(text)
    content = call_llm(messages)
    try:
        return parse_discs(content)
    except ValueError as error:
        logger.info("Hideko output was invalid, retrying once: %s", error)
        messages += [
            {"role": "assistant", "content": content},
            {
                "role": "user",
                "content": (
                    f"前回の出力は不正でした({error})。"
                    '説明を付けず、{"discs": [...]} の形の JSON オブジェクトだけを返してください。'
                ),
            },
        ]
        return parse_discs(call_llm(messages))


# ---------- 公開関数 ----------

def generate_discs(text: str | None) -> list | dict:
    if text is None or (isinstance(text, str) and not text.strip()):
        text = EMPTY_INPUT_TEXT
    if not isinstance(text, str):
        raise ValueError("text must be a string")
    raw = _generate_raw_discs(text.strip())
    if WITHOUT_SB.search(text):
        return normalize_without_sb(raw)
    # LLM が disc を {"discs": …} で包まずに直接返したときも SailingShip として扱う
    return normalize_discs([raw] if isinstance(raw, dict) else raw)


def hideko(text: str) -> str:
    """自然言語から domestic JSON(SailingShip。without_sb なら disc 1つ)の文字列を返す。"""
    return json.dumps(generate_discs(text), ensure_ascii=False)

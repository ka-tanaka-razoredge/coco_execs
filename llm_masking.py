"""LLM に値 (名前など) を書き写させないためのマスキング。

小さいモデル (llama31) は、ツールの引数を書くときに日本語の固有名詞を書き写せず、
別の漢字に化けさせる (例: 仰木 彬 → 浜本 消山。実機で確認)。そこで送信前に値を
ASCII のプレースホルダ (<<V1>>) に置き換え、応答の content と tool_calls の引数で元に戻す。

値を囲む引用符は、user のメッセージでは値ごとプレースホルダにする。

マスクするのは、user のメッセージの中で「値だとはっきりわかるもの」のうち ASCII 以外を含むものだけ:
  - `{ key: 値 }` の値
  - '…' "…" ‘…’ “…” 「…」 で囲まれた文字列
見つけた値は、user に限らず tool / assistant のメッセージに出てきても同じプレースホルダにする
(DB の結果に同じ名前が出てきたときに、答えを書く段階で化けないように)。system は変えない。
"""

import copy
import json
import re


PLACEHOLDER = "<<V{}>>"
_PLACEHOLDER_PATTERN = re.compile(r"<<V(\d+)>>")

# { key: 値 } の値 (次の , か } まで)
_BRACED_VALUE = re.compile(r"[{,]\s*[\w.\-]+\s*:\s*([^,{}]+?)\s*(?=[,}])")
_QUOTED_VALUES = (
    re.compile(r"'([^'\n]+)'"),
    re.compile(r'"([^"\n]+)"'),
    re.compile(r"‘([^’\n]+)’"),
    re.compile(r"“([^”\n]+)”"),
    re.compile(r"「([^」\n]+)」"),
)
_QUOTES = "'\"‘’“”「」"
_QUOTE_PAIRS = (("'", "'"), ('"', '"'), ("‘", "’"), ("“", "”"), ("「", "」"))


def _strip_quotes(value: str) -> str:
    value = value.strip()
    while len(value) >= 2 and value[0] in _QUOTES and value[-1] in _QUOTES:
        value = value[1:-1].strip()
    return value


def find_values(text: str) -> list[str]:
    """text の中の、マスクする値 (ASCII 以外を含むもの) を出てきた順に返す。"""
    values = []
    candidates = [match.group(1) for match in _BRACED_VALUE.finditer(text)]
    for pattern in _QUOTED_VALUES:
        candidates += [match.group(1) for match in pattern.finditer(text)]
    for candidate in candidates:
        value = _strip_quotes(candidate)
        if value and not value.isascii() and value not in values:
            values.append(value)
    return values


class Masker:
    """1 回の LLM 呼び出しぶんの対応表 (プレースホルダ → 値)。"""

    def __init__(self, messages: list[dict]):
        values: list[str] = []
        for message in messages:
            if message.get("role") == "user" and isinstance(message.get("content"), str):
                values += [value for value in find_values(message["content"]) if value not in values]
        self.values = {PLACEHOLDER.format(number): value for number, value in enumerate(values, 1)}
        # 長い値から置き換える (短い値が長い値の一部のとき、長い値を壊さないように)
        self._by_length = sorted(self.values.items(), key=lambda item: len(item[1]), reverse=True)

    def __bool__(self) -> bool:
        return bool(self.values)

    # ---------- 送信前 ----------

    def mask_text(self, text: str, *, with_quotes: bool = False) -> str:
        for placeholder, value in self._by_length:
            if with_quotes:
                # user の文では引用符ごと置き換える: 引用符が残ると、LLM が引数の JSON に \' と書いて
                # 引数がそこで切れる (実機で確認)。tool の結果などの JSON は壊さないよう値だけにする
                for opening, closing in _QUOTE_PAIRS:
                    text = text.replace(f"{opening}{value}{closing}", placeholder)
            text = text.replace(value, placeholder)
        return text

    def mask_messages(self, messages: list[dict]) -> list[dict]:
        if not self:
            return messages
        masked = copy.deepcopy(messages)
        for message in masked:
            if message.get("role") == "system":
                continue
            if isinstance(message.get("content"), str):
                message["content"] = self.mask_text(
                    message["content"], with_quotes=message.get("role") == "user"
                )
            for tool_call in message.get("tool_calls") or []:
                function = tool_call.get("function") or {}
                if isinstance(function.get("arguments"), str):
                    function["arguments"] = self._mask_arguments(function["arguments"])
        return masked

    def _mask_arguments(self, arguments: str) -> str:
        try:
            parsed = json.loads(arguments)
        except ValueError:
            return self.mask_text(arguments)
        return json.dumps(_map_strings(parsed, self.mask_text), ensure_ascii=False)

    # ---------- 受信後 ----------

    def unmask_text(self, text: str) -> str:
        return _PLACEHOLDER_PATTERN.sub(
            lambda match: self.values.get(match.group(0), match.group(0)), text
        )

    def _unmask_arguments(self, arguments: str) -> str:
        try:
            parsed = json.loads(arguments)
        except ValueError:
            return self.unmask_text(arguments)
        return json.dumps(_map_strings(parsed, self.unmask_text), ensure_ascii=False)

    def unmask_message(self, message: dict) -> dict:
        """アシスタントのメッセージ (content と tool_calls の引数) を元に戻す。"""
        if not self or not isinstance(message, dict):
            return message
        if isinstance(message.get("content"), str):
            message["content"] = self.unmask_text(message["content"])
        for tool_call in message.get("tool_calls") or []:
            function = tool_call.get("function") or {}
            if isinstance(function.get("arguments"), str):
                function["arguments"] = self._unmask_arguments(function["arguments"])
        return message

    def unmask_response(self, response):
        """chat/completions の応答 (dict) の choices[*].message を元に戻す。"""
        if not self or not isinstance(response, dict):
            return response
        for choice in response.get("choices") or []:
            if isinstance(choice, dict):
                self.unmask_message(choice.get("message"))
        return response


def _map_strings(value, function):
    if isinstance(value, str):
        return function(value)
    if isinstance(value, list):
        return [_map_strings(item, function) for item in value]
    if isinstance(value, dict):
        return {key: _map_strings(item, function) for key, item in value.items()}
    return value

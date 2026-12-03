"""LLM の出力から disc 配列 (または disc 1つ) を取り出す。"""

import json
import re


_CODE_FENCE = re.compile(r"```(?:json)?\s*(.*?)```", re.DOTALL | re.IGNORECASE)


def parse_discs(content: str) -> list | dict:
    """{"discs": [...]}、配列だけ、コードブロック付き、前後に文章がある出力を受け付ける。

    `type` を持つオブジェクト(without_sb のとき LLM が返す disc 1つ)は、そのオブジェクトを返す。
    disc 配列としても disc としても読めなければ ValueError(メッセージは再生成の指示にそのまま使う)。
    """
    text = content.strip()
    fenced = _CODE_FENCE.search(text)
    if fenced:
        text = fenced.group(1).strip()

    try:
        value = json.loads(text)
    except ValueError:
        starts = [index for index in (text.find("{"), text.find("[")) if index >= 0]
        end = max(text.rfind("}"), text.rfind("]"))
        if not starts or end < 0:
            raise ValueError("出力に JSON が見つかりません") from None
        try:
            value = json.loads(text[min(starts):end + 1])
        except ValueError as error:
            raise ValueError(f"JSON として読めません: {error}") from None

    # Magazine などの disc 自身も discs を持つので、type の有無で先に見分ける
    if isinstance(value, dict) and "type" in value:
        return value
    if isinstance(value, dict) and isinstance(value.get("discs"), list):
        return value["discs"]
    if isinstance(value, list):
        return value
    raise ValueError('トップレベルが {"discs": [...]} または disc 1つ ({"type": …}) の形になっていません')

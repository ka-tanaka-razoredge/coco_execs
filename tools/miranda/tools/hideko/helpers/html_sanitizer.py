"""configurations/rules/html.md で禁止した HTML を取り除く。

対象は <script>、on* 属性、javascript: URL。lxml などで組み立て直すと引用符などの
書き方が変わるため、正規表現で該当部分だけを取り除き、それ以外は元のまま残す。
"""

import html
import re


_SCRIPT_ELEMENT = re.compile(r"<script\b[^>]*>.*?</script\s*>", re.DOTALL | re.IGNORECASE)
_SCRIPT_TAG = re.compile(r"</?script\b[^>]*>", re.IGNORECASE)
_TAG = re.compile(r"<[a-zA-Z][^<>]*>")
_ATTRIBUTE = re.compile(
    r"""[\s/]+([^\s"'<>/=]+)(?:\s*=\s*("[^"]*"|'[^']*'|[^\s"'<>]+))?"""
)
_URL_NOISE = re.compile(r"[\s\x00-\x1f]+")


def _is_dangerous_attribute(name: str, raw_value: str | None) -> bool:
    if name.lower().startswith("on"):
        return True
    if raw_value is None:
        return False
    value = raw_value[1:-1] if raw_value[:1] in "\"'" else raw_value
    value = _URL_NOISE.sub("", html.unescape(value)).lower()
    return value.startswith("javascript:")


def _clean_tag(match: re.Match) -> str:
    tag = match.group(0)
    return _ATTRIBUTE.sub(
        lambda attribute: "" if _is_dangerous_attribute(attribute.group(1), attribute.group(2)) else attribute.group(0),
        tag,
    )


def sanitize_html(value: str) -> str:
    """<script>、on* 属性、javascript: URL を取り除く。それ以外の書き方はそのまま残す。"""
    value = _SCRIPT_ELEMENT.sub("", value)
    value = _SCRIPT_TAG.sub("", value)
    return _TAG.sub(_clean_tag, value)


def sanitize_value(value):
    """文字列・配列・オブジェクトを再帰的にたどり、すべての文字列に sanitize_html をかける。"""
    if isinstance(value, str):
        return sanitize_html(value)
    if isinstance(value, list):
        return [sanitize_value(item) for item in value]
    if isinstance(value, dict):
        return {key: sanitize_value(item) for key, item in value.items()}
    return value

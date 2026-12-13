"""Hideko のツール generate_discs。

中身は Miranda の hideko ツールと同じ (generate_discs を呼ぶだけ) で、冗長なのは承知のうえ。
Andy や Yukari と同じく「agent が自分のツールを持つ」形にそろえるために置いている
(list_miranda_tools(agent="hideko") と、/tools の符帳 #generate_discs で使う)。
"""

from ..agent import generate_discs


TOOL_SPEC = {
    "type": "function",
    "function": {
        "name": "generate_discs",
        "description": (
            "Hideko's tool: convert a natural-language description into domestic JSON, the disc "
            "array that a SailingShip (Tank) renders (a single disc object when the text says "
            "'without_sb'). Pass the user's request text as-is; do not write JSON yourself."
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

__all__ = ["TOOL_SPEC", "generate_discs"]

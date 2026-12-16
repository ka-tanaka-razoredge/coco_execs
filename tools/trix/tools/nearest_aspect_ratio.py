"""Pick the common aspect ratio closest to a width ÷ height value."""

import math

PRESET_ASPECT_RATIOS = ("1:1", "16:9", "3:2", "2:3", "3:4", "4:3", "9:16", "4:5", "5:4")

NEAREST_ASPECT_RATIO_TOOL = {
    "type": "function",
    "function": {
        "name": "get_nearest_aspect_ratio",
        "description": (
            "Find which common aspect ratio ("
            + ", ".join(PRESET_ASPECT_RATIOS)
            + ") is closest to a width ÷ height value. "
            "Pass the ratio value returned by get_media_aspect_ratio. Read-only."
        ),
        "parameters": {
            "type": "object",
            "properties": {
                "ratio": {
                    "type": "number",
                    "description": "Width divided by height, e.g. 1.776133.",
                }
            },
            "required": ["ratio"],
        },
    },
}


def _preset_value(preset: str) -> float:
    width, height = map(int, preset.split(":"))
    return width / height


def get_nearest_aspect_ratio(args: dict) -> dict:
    """Return the preset width:height closest to ratio, compared on a log scale."""
    raw = args.get("ratio")
    try:
        ratio = float(raw)
    except (TypeError, ValueError) as error:
        raise ValueError(f"ratio must be a number (width ÷ height), got {raw!r}") from error
    if not math.isfinite(ratio) or ratio <= 0:
        raise ValueError(f"ratio must be a positive number, got {raw!r}")

    nearest = min(PRESET_ASPECT_RATIOS, key=lambda preset: abs(math.log(ratio) - math.log(_preset_value(preset))))
    return {
        "ratio": ratio,
        "nearest_aspect_ratio": nearest,
        "nearest_ratio": round(_preset_value(nearest), 6),
    }

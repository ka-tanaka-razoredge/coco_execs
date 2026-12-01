"""Sphere markers on DAZ Studio nodes, built from scripts/attach_sphere_markers.dsa."""

import json
import math
import re
from pathlib import Path

SPHERE_SCRIPT_PATH = Path(__file__).resolve().parent / "scripts" / "attach_sphere_markers.dsa"
SPHERE_TOOL_NAME = "attach_daz_sphere_markers"

DEFAULT_DIAMETER = 1.3
MAX_DIAMETER = 1000.0
DEFAULT_SPHERE_TARGETS = [
    {"prefix": "TM_SL", "color": [0, 200, 255]},
    {"prefix": "TM_SR", "color": [255, 150, 0]},
    {"prefix": "TM_FIN", "color": [255, 220, 0]},
    {"prefix": "TM_KNOT", "color": [255, 0, 180]},
]
DEFAULT_COLOR = [0, 200, 255]

_CONFIG_LINE = re.compile(r"^(\s*)var CFG = .*// COCO_CONFIG$", re.MULTILINE)

SPHERE_TOOL = {
    "type": "function",
    "function": {
        "name": SPHERE_TOOL_NAME,
        "description": (
            "Create sphere nodes (球Node / 球マーカー) by attaching a sphere mesh to existing DAZ Studio nodes "
            "whose label starts with a prefix (or equals a label when exact is true). Use this, not "
            "modify_daz_scene, whenever the user asks for sphere nodes or sphere markers. An existing object "
            "on the node is replaced and the node is made visible. Without targets it marks the TM point nodes: "
            "TM_SL cyan, TM_SR orange, TM_FIN yellow, TM_KNOT magenta. Like modify_daz_scene it runs only "
            "after the user approves it."
        ),
        "parameters": {
            "type": "object",
            "properties": {
                "targets": {
                    "type": "array",
                    "description": "Nodes to mark. Omit for the default TM_SL / TM_SR / TM_FIN / TM_KNOT nodes.",
                    "items": {
                        "type": "object",
                        "properties": {
                            "prefix": {"type": "string", "description": "Node label prefix, e.g. TM_SL"},
                            "exact": {
                                "type": "boolean",
                                "description": "true to match only the node whose label equals prefix (one sphere node)",
                            },
                            "color": {
                                "type": "array",
                                "items": {"type": "integer"},
                                "description": "Diffuse colour [r, g, b], each 0-255",
                            },
                        },
                        "required": ["prefix"],
                    },
                },
                "diameter": {"type": "number", "description": f"Sphere diameter in cm. Default {DEFAULT_DIAMETER}"},
            },
        },
    },
}


def _diameter(value) -> float:
    if value is None:
        return DEFAULT_DIAMETER
    if isinstance(value, bool) or not isinstance(value, (int, float)) or not math.isfinite(value):
        raise ValueError("diameter must be a number")
    if not 0 < value <= MAX_DIAMETER:
        raise ValueError(f"diameter must be greater than 0 and at most {MAX_DIAMETER:g} cm")
    return float(value)


def _job(target) -> dict:
    if not isinstance(target, dict):
        raise ValueError("Each target must be an object with a prefix")
    prefix = target.get("prefix")
    if not isinstance(prefix, str) or not prefix.strip():
        raise ValueError("Each target needs a non-empty prefix (node label prefix)")
    color = target.get("color", DEFAULT_COLOR)
    if (
        not isinstance(color, list)
        or len(color) != 3
        or not all(isinstance(c, int) and not isinstance(c, bool) and 0 <= c <= 255 for c in color)
    ):
        raise ValueError(f"color for {prefix!r} must be [r, g, b] with integers 0-255")
    return {
        "prefix": prefix.strip(),
        "r": color[0],
        "g": color[1],
        "b": color[2],
        "exact": bool(target.get("exact", False)),
    }


def build_sphere_marker_script(targets=None, diameter=None) -> str:
    """Return the DazScript that attaches sphere markers to the target nodes."""
    if targets is None:
        targets = DEFAULT_SPHERE_TARGETS
    if not isinstance(targets, list) or not targets:
        raise ValueError("targets must be a non-empty list, or omitted for the default TM nodes")
    config = {"diameter": _diameter(diameter), "jobs": [_job(target) for target in targets]}

    template = SPHERE_SCRIPT_PATH.read_text(encoding="utf-8")
    script, count = _CONFIG_LINE.subn(
        lambda m: f"{m.group(1)}var CFG = {json.dumps(config, ensure_ascii=False)}; // COCO_CONFIG",
        template,
        count=1,
    )
    if count != 1:
        raise RuntimeError(f"COCO_CONFIG line not found in {SPHERE_SCRIPT_PATH.name}")
    return script


def propose_sphere_markers(args: dict) -> dict:
    """Validate the call and return {summary, script} for the user to approve."""
    targets = args.get("targets") or None
    script = build_sphere_marker_script(targets, args.get("diameter"))
    jobs = targets or DEFAULT_SPHERE_TARGETS
    names = ", ".join(
        (f"{t['prefix'].strip()}" if t.get("exact") else f"{t['prefix'].strip()}*") for t in jobs
    )
    diameter = _diameter(args.get("diameter"))
    summary = f"{names} のノードに直径 {diameter:g}cm の球マーカーを付けます（既存のオブジェクトは置き換え、表示をオンにします）。"
    return {"summary": summary, "script": script}

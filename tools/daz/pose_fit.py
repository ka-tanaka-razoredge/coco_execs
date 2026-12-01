"""Build a DAZ pose-fitting script from a photo (MediaPipe Pose) or a text / document description.

Both inputs become the same thing: a direction per body segment in the body frame
[left, up, forward]. scripts/fit_pose.dsa then rotates the figure's bones in DAZ Studio
until each segment points that way.
"""

import json
import math
import os
import re
from pathlib import Path

from tools.daz.compare import UPLOADS_DIR
from tools.daz.errors import DazUserMessage
from tools.daz.poses import POSE_PRESETS, build_pose_script

FIT_SCRIPT_PATH = Path(__file__).resolve().parent / "scripts" / "fit_pose.dsa"
POSE_MODEL_PATH = Path(
    os.environ.get("COCO_POSE_MODEL", Path(__file__).resolve().parent / "models" / "pose_landmarker_heavy.task")
)
DOCUMENT_TEXT_LIMIT = 1500
MIN_VISIBILITY = 0.5

POSE_IMAGE_TOOL_NAME = "pose_from_image"
POSE_TEXT_TOOL_NAME = "pose_from_description"
POSE_DOCUMENT_TOOL_NAME = "read_pose_document"

SEGMENTS = [
    "upper_arm_l", "forearm_l", "upper_arm_r", "forearm_r",
    "thigh_l", "shin_l", "thigh_r", "shin_r", "head",
]

# MediaPipe Pose landmark indices: (from, to) of each segment. Pairs are averaged.
_LANDMARK_SEGMENTS = {
    "upper_arm_l": (11, 13), "forearm_l": (13, 15),
    "upper_arm_r": (12, 14), "forearm_r": (14, 16),
    "thigh_l": (23, 25), "shin_l": (25, 27),
    "thigh_r": (24, 26), "shin_r": (26, 28),
    "head": ((7, 8), (2, 5)),  # ears -> eyes: the way the face points
}

# Words for text descriptions, in the body frame [left, up, forward].
_WORDS = {
    "down": (0, -1, 0), "up": (0, 1, 0), "forward": (0, 0, 1), "back": (0, 0, -1),
    "left": (1, 0, 0), "right": (-1, 0, 0),
}
_WORD_ALIASES = {
    "下": "down", "上": "up", "前": "forward", "後": "back", "後ろ": "back", "外": "out", "横": "out",
    "内": "in", "左": "left", "右": "right", "backward": "back", "front": "forward", "side": "out",
    "across": "in", "inward": "in", "outward": "out", "straight": "", "and": "",
}

_DIRECTION_HELP = (
    "Each value is words joined by spaces: down, up, forward, back, out (away from the body's centre "
    "on that limb's side), in (across the body), left, right; e.g. 'forward down', 'out', 'in up'. "
    "Directions are the figure's own (its left, its front). For head: the way the face points, e.g. 'forward', "
    "'forward down', 'left'. Upper arm/thigh = shoulder->elbow / hip->knee; forearm/shin = elbow->wrist / knee->ankle."
)

POSE_FIT_TOOLS = [
    {
        "type": "function",
        "function": {
            "name": POSE_IMAGE_TOOL_NAME,
            "description": (
                "Build a pose for a DAZ figure from a photo the user attached: estimates the person's 3D pose "
                "and fits the figure's arms, legs and head to it. Use it when the user asks to pose a figure "
                "like an attached image (写真のポーズ). Runs only after the user approves it."
            ),
            "parameters": {
                "type": "object",
                "properties": {
                    "image_path": {"type": "string", "description": "Path copied exactly from the 添付ファイル list"},
                    "figure": {"type": "string", "description": "Figure label. Omit for the selected / only figure."},
                },
                "required": ["image_path"],
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": POSE_TEXT_TOOL_NAME,
            "description": (
                "Build a pose for a DAZ figure from a description (the user's words or a document read with "
                "read_pose_document): give the direction of each limb segment that the text mentions. "
                + _DIRECTION_HELP + " For 腕組み / arms crossed pass preset arms_crossed instead of segments. "
                "Runs only after the user approves it."
            ),
            "parameters": {
                "type": "object",
                "properties": {
                    "segments": {
                        "type": "object",
                        "description": "Segment -> direction words. Omit segments the description does not mention.",
                        "properties": {name: {"type": "string"} for name in SEGMENTS},
                    },
                    "preset": {
                        "type": "string",
                        "enum": sorted(POSE_PRESETS),
                        "description": "Only for a named pose: arms_crossed = 腕組み. Omit when giving segments.",
                    },
                    "figure": {"type": "string", "description": "Figure label. Omit for the selected / only figure."},
                },
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": POSE_DOCUMENT_TOOL_NAME,
            "description": (
                "Read the text of an attached document (txt, md or pdf) that describes a pose, so you can "
                "then call pose_from_description. Read-only."
            ),
            "parameters": {
                "type": "object",
                "properties": {
                    "document_path": {"type": "string", "description": "Path copied exactly from the 添付ファイル list"}
                },
                "required": ["document_path"],
            },
        },
    },
]

_CONFIG_LINE = re.compile(r"^(\s*)var CFG = .*// COCO_CONFIG$", re.MULTILINE)


def _unit(v):
    length = math.sqrt(sum(c * c for c in v))
    if length < 1e-9:
        raise ValueError("zero-length direction")
    return [c / length for c in v]


def _sub(a, b):
    return [a[i] - b[i] for i in range(3)]


def _dot(a, b):
    return sum(a[i] * b[i] for i in range(3))


def _cross(a, b):
    return [a[1] * b[2] - a[2] * b[1], a[2] * b[0] - a[0] * b[2], a[0] * b[1] - a[1] * b[0]]


def _mid(a, b):
    return [(a[i] + b[i]) / 2 for i in range(3)]


def body_frame(l_shoulder, r_shoulder, l_hip, r_hip):
    """Return (left, up, forward) unit vectors; works in any right-handed coordinate system."""
    left = _unit([l_shoulder[i] - r_shoulder[i] + l_hip[i] - r_hip[i] for i in range(3)])
    up_raw = _sub(_mid(l_shoulder, r_shoulder), _mid(l_hip, r_hip))
    d = _dot(up_raw, left)
    up = _unit([up_raw[i] - d * left[i] for i in range(3)])
    return left, up, _cross(left, up)


def landmarks_to_targets(landmarks, visibility=None) -> dict:
    """MediaPipe world landmarks (33 x [x, y, z]) -> {segment: [left, up, forward]}."""
    if len(landmarks) < 33:
        raise ValueError("Expected 33 pose landmarks")
    left, up, fwd = body_frame(landmarks[11], landmarks[12], landmarks[23], landmarks[24])

    def point(index):
        if isinstance(index, tuple):
            return _mid(landmarks[index[0]], landmarks[index[1]])
        return landmarks[index]

    def visible(index):
        if visibility is None:
            return True
        indices = index if isinstance(index, tuple) else (index,)
        return all(visibility[i] >= MIN_VISIBILITY for i in indices)

    targets = {}
    for name, (start, end) in _LANDMARK_SEGMENTS.items():
        if not (visible(start) and visible(end)):
            continue
        try:
            d = _unit(_sub(point(end), point(start)))
        except ValueError:
            continue
        targets[name] = [round(_dot(d, left), 3), round(_dot(d, up), 3), round(_dot(d, fwd), 3)]
    return targets


def parse_direction(segment: str, value) -> list:
    """'forward down' / [l, u, f] -> unit vector in the body frame."""
    if isinstance(value, (list, tuple)):
        if len(value) != 3 or not all(isinstance(c, (int, float)) and math.isfinite(c) for c in value):
            raise ValueError(f"{segment}: a vector must be three numbers [left, up, forward]")
        return [round(c, 3) for c in _unit(list(value))]
    if not isinstance(value, str) or not value.strip():
        raise ValueError(f"{segment}: give direction words such as 'forward down'")
    side = -1 if segment.endswith("_r") else 1
    total = [0.0, 0.0, 0.0]
    for raw in re.split(r"[\s,_/+・、]+", value.strip().lower()):
        word = _WORD_ALIASES.get(raw, raw)
        if not word:
            continue
        if word == "out":
            vector = (side, 0, 0)
        elif word == "in":
            vector = (-side, 0, 0)
        elif word in _WORDS:
            vector = _WORDS[word]
        else:
            raise ValueError(f"{segment}: unknown direction word {raw!r}. {_DIRECTION_HELP}")
        total = [total[i] + vector[i] for i in range(3)]
    try:
        return [round(c, 3) for c in _unit(total)]
    except ValueError:
        raise ValueError(f"{segment}: the words in {value!r} cancel out") from None


def build_fit_script(targets: dict, figure=None) -> str:
    unknown = sorted(set(targets) - set(SEGMENTS))
    if unknown:
        raise ValueError(f"Unknown segments {unknown}; use {', '.join(SEGMENTS)}")
    if not targets:
        raise ValueError("No segment directions to fit")
    if figure is not None and (not isinstance(figure, str) or not figure.strip()):
        raise ValueError("figure must be the figure's label")
    config = {"figure": figure.strip() if figure else None, "targets": targets}
    template = FIT_SCRIPT_PATH.read_text(encoding="utf-8")
    script, count = _CONFIG_LINE.subn(
        lambda m: f"{m.group(1)}var CFG = {json.dumps(config, ensure_ascii=False)}; // COCO_CONFIG", template, count=1
    )
    if count != 1:
        raise RuntimeError(f"COCO_CONFIG line not found in {FIT_SCRIPT_PATH.name}")
    return script


def _uploaded_file(raw) -> Path:
    if not isinstance(raw, str) or not raw.strip():
        raise ValueError("A path from the 添付ファイル list is required")
    path = Path(raw.strip()).resolve()
    if UPLOADS_DIR.resolve() not in path.parents:
        raise ValueError("Only files attached in the chat (uploads/) can be read")
    if not path.is_file():
        raise FileNotFoundError(f"Attached file not found: {raw}. Use the exact path from the 添付ファイル list.")
    return path


def estimate_landmarks(image_path: Path):
    """Run MediaPipe Pose Landmarker; return (world landmarks, visibility) of the most prominent person."""
    try:
        import mediapipe as mp
        from mediapipe.tasks.python import BaseOptions, vision
    except ImportError as error:
        raise RuntimeError(
            "Photo pose estimation needs MediaPipe: pip install mediapipe (in coco_execs/.venv)"
        ) from error
    if not POSE_MODEL_PATH.is_file():
        raise RuntimeError(
            f"Pose model not found: {POSE_MODEL_PATH}. Download pose_landmarker_heavy.task from "
            "https://storage.googleapis.com/mediapipe-models/pose_landmarker/pose_landmarker_heavy/float16/latest/"
            "pose_landmarker_heavy.task or set COCO_POSE_MODEL."
        )
    options = vision.PoseLandmarkerOptions(
        base_options=BaseOptions(model_asset_path=str(POSE_MODEL_PATH)),
        running_mode=vision.RunningMode.IMAGE,
        num_poses=1,
    )
    with vision.PoseLandmarker.create_from_options(options) as landmarker:
        result = landmarker.detect(mp.Image.create_from_file(str(image_path)))
    if not result.pose_world_landmarks:
        raise DazUserMessage(
            "画像から人物を検出できませんでした。姿勢推定は写真や 3D レンダリング向けで、線画やイラストは"
            "検出できないことがあります。腕・脚・頭の向きを文章で教えていただければ、その説明からポーズを作れます。"
        )
    world = result.pose_world_landmarks[0]
    return [[p.x, p.y, p.z] for p in world], [p.visibility for p in world]


def propose_pose_from_image(args: dict) -> dict:
    image = _uploaded_file(args.get("image_path"))
    landmarks, visibility = estimate_landmarks(image)
    targets = landmarks_to_targets(landmarks, visibility)
    if not targets:
        raise ValueError("The person's arms, legs and head were not visible enough in the image")
    figure = args.get("figure") or None
    skipped = [name for name in SEGMENTS if name not in targets]
    summary = f"{figure or '選択中（またはシーン内の唯一）のフィギュア'} に写真のポーズを当てはめます（{len(targets)} 部位"
    summary += f"、見えない部位 {', '.join(skipped)} は変更しません）。" if skipped else "）。"
    return {"summary": summary, "script": build_fit_script(targets, figure), "targets": targets}


def propose_pose_from_description(args: dict) -> dict:
    segments = args.get("segments")
    preset = args.get("preset") or None
    figure = args.get("figure") or None
    target = figure or "選択中（またはシーン内の唯一）のフィギュア"
    if preset and not segments:
        if preset not in POSE_PRESETS:
            raise ValueError(f"Unknown preset {preset!r}; available: {', '.join(sorted(POSE_PRESETS))}")
        label = POSE_PRESETS[preset]["label"]
        return {"summary": f"{target} に{label}のポーズを設定します。", "script": build_pose_script(figure, preset)}
    if isinstance(segments, str):
        try:
            segments = json.loads(segments)
        except ValueError as error:
            raise ValueError("segments must be an object {segment: 'direction words'}") from error
    if not isinstance(segments, dict) or not segments:
        raise ValueError(f"segments must name at least one of {', '.join(SEGMENTS)}")
    targets = {name: parse_direction(name, value) for name, value in segments.items() if value not in (None, "")}
    script = build_fit_script(targets, figure)
    described = ", ".join(f"{name}={segments[name]}" for name in targets)
    return {"summary": f"{target} に説明どおりのポーズを当てはめます（{described}）。", "script": script, "targets": targets}


def read_pose_document(args: dict) -> dict:
    path = _uploaded_file(args.get("document_path"))
    suffix = path.suffix.lower()
    if suffix == ".pdf":
        try:
            import pymupdf
        except ImportError as error:
            raise RuntimeError("Reading PDF needs pymupdf (pip install pymupdf)") from error
        with pymupdf.open(path) as document:
            text = "\n".join(page.get_text() for page in document)
    elif suffix in (".txt", ".md", ".text", ".csv", ".json", ".yaml", ".yml"):
        text = path.read_text(encoding="utf-8", errors="replace")
    else:
        raise ValueError(f"Unsupported document type {suffix}; use txt, md or pdf (photos: pose_from_image)")
    text = text.strip()
    if not text:
        raise ValueError("The document has no text (a scanned PDF? attach it as an image instead)")
    return {
        "success": True,
        "text": text[:DOCUMENT_TEXT_LIMIT],
        "truncated": len(text) > DOCUMENT_TEXT_LIMIT,
        "next": "Call pose_from_description with the direction of each segment the text describes.",
    }

"""Read the displayed dimensions and aspect ratio of a media file attached in chat."""

import json
import math
import re
import shutil
import subprocess
from pathlib import Path

from PIL import Image, ImageOps

PROJECT_ROOT = Path(__file__).resolve().parents[3]
UPLOADS_DIR = PROJECT_ROOT / "uploads"
VIDEO_EXTENSIONS = {".avi", ".m4v", ".mkv", ".mov", ".mp4", ".mpeg", ".mpg", ".webm"}
VIDEO_PROBE_TIMEOUT_SECONDS = 15

ASPECT_RATIO_TOOL = {
    "type": "function",
    "function": {
        "name": "get_media_aspect_ratio",
        "description": (
            "Get the pixel dimensions and aspect ratio of an image or video attached in this chat. "
            "Pass the exact path shown in the 添付ファイル list. Read-only."
        ),
        "parameters": {
            "type": "object",
            "properties": {
                "media_path": {
                    "type": "string",
                    "description": "Path of the attached image or video, copied from the 添付ファイル list.",
                }
            },
            "required": ["media_path"],
        },
    },
}


def _uploaded_media(raw: str) -> Path:
    if not isinstance(raw, str) or not raw.strip():
        raise ValueError("media_path is required: copy it from the 添付ファイル list")

    raw = raw.strip().strip("`'\"")
    candidate = Path(raw)
    if not candidate.is_absolute():
        candidate = PROJECT_ROOT / raw if raw.startswith("uploads/") else UPLOADS_DIR / candidate.name

    resolved = candidate.resolve()
    if resolved.parent != UPLOADS_DIR.resolve():
        raise PermissionError(f"Only files attached in the chat (under {UPLOADS_DIR}) can be read")
    if not resolved.is_file():
        raise FileNotFoundError(f"Attached media file not found: {raw}. Use the exact path from the 添付ファイル list.")
    return resolved


def _ratio(width: int, height: int) -> str:
    divisor = math.gcd(width, height)
    return f"{width // divisor}:{height // divisor}"


def _opencv_video_dimensions(path: Path) -> tuple[int, int, str, float]:
    try:
        import cv2
    except ImportError as error:
        raise RuntimeError("Reading video dimensions requires ffprobe or OpenCV") from error

    capture = cv2.VideoCapture(str(path))
    try:
        if not capture.isOpened():
            raise ValueError("Could not open the attached video")
        orientation_auto = getattr(cv2, "CAP_PROP_ORIENTATION_AUTO", None)
        orientation_auto_disabled = orientation_auto is None or capture.set(orientation_auto, 0)
        if orientation_auto_disabled:
            width = round(capture.get(cv2.CAP_PROP_FRAME_WIDTH))
            height = round(capture.get(cv2.CAP_PROP_FRAME_HEIGHT))
            orientation_meta = getattr(cv2, "CAP_PROP_ORIENTATION_META", None)
            rotation = round(capture.get(orientation_meta)) if orientation_meta is not None else 0
        else:
            read, frame = capture.read()
            if not read:
                raise ValueError("Could not read a video frame to determine its display dimensions")
            height, width = frame.shape[:2]
            rotation = 0
    finally:
        capture.release()

    if width <= 0 or height <= 0:
        raise ValueError("Video metadata does not contain valid dimensions")
    if abs(rotation) % 180 == 90:
        width, height = height, width
    aspect_ratio = _ratio(width, height)
    return width, height, aspect_ratio, round(width / height, 6)


def _video_dimensions(path: Path) -> tuple[int, int, str, float]:
    ffprobe = shutil.which("ffprobe")
    if ffprobe is None:
        return _opencv_video_dimensions(path)

    try:
        result = subprocess.run(
            [
                ffprobe,
                "-v",
                "error",
                "-select_streams",
                "v:0",
                "-show_entries",
                "stream=width,height,display_aspect_ratio:stream_tags=rotate:stream_side_data=rotation",
                "-of",
                "json",
                str(path),
            ],
            capture_output=True,
            text=True,
            timeout=VIDEO_PROBE_TIMEOUT_SECONDS,
            check=False,
        )
    except subprocess.TimeoutExpired as error:
        raise RuntimeError(f"Reading video dimensions timed out after {VIDEO_PROBE_TIMEOUT_SECONDS} seconds") from error
    if result.returncode:
        raise ValueError(f"Could not read video metadata: {result.stderr.strip()[:300]}")

    try:
        streams = json.loads(result.stdout).get("streams", [])
    except (json.JSONDecodeError, AttributeError) as error:
        raise ValueError("ffprobe returned invalid video metadata") from error
    if not streams:
        raise ValueError("No video stream was found in the attached media file")

    stream = streams[0]
    try:
        width, height = int(stream["width"]), int(stream["height"])
    except (KeyError, TypeError, ValueError) as error:
        raise ValueError("Video metadata does not contain valid dimensions") from error
    if width <= 0 or height <= 0:
        raise ValueError("Video metadata does not contain valid dimensions")

    rotation = 0
    for data in stream.get("side_data_list", []):
        if data.get("rotation") is not None:
            rotation = round(float(data["rotation"]))
            break
    if rotation == 0:
        rotation = round(float(stream.get("tags", {}).get("rotate", 0)))

    rotated = abs(rotation) % 180 == 90
    if rotated:
        width, height = height, width

    match = re.fullmatch(r"(\d+):(\d+)", stream.get("display_aspect_ratio") or "")
    if match and int(match.group(1)) > 0 and int(match.group(2)) > 0:
        ratio_width, ratio_height = map(int, match.groups())
        if rotated:
            ratio_width, ratio_height = ratio_height, ratio_width
        aspect_ratio = f"{ratio_width}:{ratio_height}"
        ratio = round(ratio_width / ratio_height, 6)
    else:
        aspect_ratio = _ratio(width, height)
        ratio = round(width / height, 6)
    return width, height, aspect_ratio, ratio


def get_media_aspect_ratio(args: dict) -> dict:
    """Return display dimensions and a reduced width:height ratio for a chat attachment."""
    path = _uploaded_media(args.get("media_path"))
    if path.suffix.lower() in VIDEO_EXTENSIONS:
        width, height, aspect_ratio, ratio = _video_dimensions(path)
        media_type = "video"
    else:
        try:
            with Image.open(path) as image:
                width, height = ImageOps.exif_transpose(image).size
        except Image.UnidentifiedImageError as error:
            raise ValueError(f"Unsupported or unreadable image format: {path.suffix or '(no extension)'}") from error
        media_type = "image"
        aspect_ratio = _ratio(width, height)
        ratio = round(width / height, 6)

    if width <= 0 or height <= 0:
        raise ValueError("Media dimensions must be positive")

    return {
        "file": path.name,
        "media_type": media_type,
        "width": width,
        "height": height,
        "aspect_ratio": aspect_ratio,
        "ratio": ratio,
    }

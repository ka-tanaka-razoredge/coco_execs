"""Compare a DAZ Studio viewport capture with an image the user pasted into the chat UI."""

import base64
import json
import os
import re
import shutil
import uuid
from pathlib import Path

import requests

PROJECT_ROOT = Path(__file__).resolve().parents[2]
UPLOADS_DIR = PROJECT_ROOT / "uploads"
GENERATED_DIR = PROJECT_ROOT / "generated"

# Per-channel difference (0-255) above which a pixel counts as changed.
CHANGED_PIXEL_THRESHOLD = 32
# Long side of each panel in the side-by-side comparison image.
PANEL_MAX_SIDE = 640

LOCALAI_URL = os.environ.get("LOCALAI_URL", "http://localhost:8823/v1/chat/completions")
# A LocalAI model that accepts images (e.g. a Qwen2-VL or LLaVA config). Unset = no visual comparison.
VISION_MODEL = os.environ.get("COCO_VISION_MODEL", "").strip()
VISION_TIMEOUT_SECONDS = 180
VISION_PROMPT = (
    "Image 1 is a capture of the DAZ Studio viewport. Image 2 is a reference image the user provided. "
    "Compare them: say whether they show the same scene, then list concrete differences in figure pose, "
    "camera angle and framing, lighting, materials and colors, and objects present or missing. "
    "Answer in Japanese, briefly, as a bullet list."
)

COMPARE_TOOL = {
    "type": "function",
    "function": {
        "name": "compare_with_daz_capture",
        "description": (
            "Capture the current DAZ Studio viewport as an image and compare it with an image the user "
            "attached (pasted) in the chat. Returns pixel difference numbers, a comparison image and, when a "
            "vision model is configured, a description of visual differences. Does not change the scene. "
            "Only for comparing; to pose a figure like the attached image use pose_from_image."
        ),
        "parameters": {
            "type": "object",
            "properties": {
                "image_path": {
                    "type": "string",
                    "description": "Path of the attached image, copied exactly from the 添付ファイル list in the user message.",
                }
            },
            "required": ["image_path"],
        },
    },
}

# DazScript that saves the active 3D viewport to a temp PNG and returns its path.
_CAPTURE_SCRIPT = """(function(){
  var vm = MainWindow.getViewportMgr();
  var vp = vm ? vm.getActiveViewport() : null;
  var v3 = vp ? vp.get3DViewport() : null;
  if (!v3) { throw new Error('No active 3D viewport in DAZ Studio'); }
  if (typeof v3.captureImage !== 'function') { throw new Error('Dz3DViewport.captureImage is not available in this DAZ Studio version'); }
  var image = v3.captureImage();
  var path = App.getTempPath() + '/' + %s;
  if (!image || !image.save(path)) { throw new Error('Could not save the viewport capture to ' + path); }
  return {path: path, width: image.width, height: image.height};
})()"""


def _require_pillow():
    try:
        from PIL import Image, ImageChops, ImageOps, ImageStat
    except ImportError as error:
        raise RuntimeError("Pillow is required for image comparison: pip install -r requirements.txt") from error
    return Image, ImageChops, ImageOps, ImageStat


def to_local_path(daz_path: str) -> Path:
    """Map a Windows path returned by DAZ Studio to a path this process can open (WSL: /mnt/<drive>/...)."""
    match = re.match(r"^([A-Za-z]):[\\/](.*)$", daz_path)
    if os.name == "nt" or not match:
        return Path(daz_path)
    drive, rest = match.groups()
    return Path("/mnt") / drive.lower() / rest.replace("\\", "/")


def resolve_uploaded_image(image_path: str) -> Path:
    """Accept only files the chat UI uploaded; the model passes the path from the user message."""
    raw = (image_path or "").strip().strip("`'\"")
    if not raw:
        raise ValueError("image_path is required: copy it from the 添付ファイル list in the user message")
    candidate = Path(raw)
    if not candidate.is_absolute():
        candidate = PROJECT_ROOT / raw if raw.startswith("uploads/") else UPLOADS_DIR / candidate.name
    resolved = candidate.resolve()
    if resolved.parent != UPLOADS_DIR.resolve():
        raise PermissionError(f"Only images attached in the chat (under {UPLOADS_DIR}) can be compared: {raw}")
    if not resolved.is_file():
        raise FileNotFoundError(f"Attached image not found: {raw}. Use the exact path from the 添付ファイル list.")
    return resolved


def capture_daz_viewport(execute_script, compare_id: str) -> Path:
    """Save the DAZ viewport into generated/ and return the local path."""
    name = f"coco_capture_{compare_id}.png"
    result = execute_script(_CAPTURE_SCRIPT % json.dumps(name)).get("result") or {}
    daz_path = result.get("path") if isinstance(result, dict) else None
    if not daz_path:
        raise RuntimeError(f"DAZ Studio did not return a capture path: {result!r}")
    source = to_local_path(daz_path)
    GENERATED_DIR.mkdir(parents=True, exist_ok=True)
    target = GENERATED_DIR / f"daz_capture_{compare_id}.png"
    shutil.move(str(source), target)
    return target


def _fit(image, max_side: int):
    scale = max_side / max(image.size)
    if scale >= 1:
        return image
    return image.resize((max(1, round(image.width * scale)), max(1, round(image.height * scale))))


def pixel_compare(capture_path: Path, pasted_path: Path, output_path: Path) -> dict:
    """Compare two images pixel by pixel and save capture | pasted | difference side by side."""
    Image, ImageChops, ImageOps, ImageStat = _require_pillow()
    with Image.open(capture_path) as a, Image.open(pasted_path) as b:
        capture = ImageOps.exif_transpose(a).convert("RGB")
        pasted = ImageOps.exif_transpose(b).convert("RGB")

    capture_size, pasted_size = capture.size, pasted.size
    # Compare at the capture's resolution so both images cover the same pixel grid.
    resized = pasted.resize(capture_size, Image.LANCZOS) if pasted_size != capture_size else pasted

    gray = ImageChops.difference(capture, resized).convert("L")
    mean_diff = ImageStat.Stat(gray).mean[0] / 255
    histogram = gray.histogram()
    total = capture_size[0] * capture_size[1]
    changed = sum(histogram[CHANGED_PIXEL_THRESHOLD + 1 :])
    mask = gray.point(lambda v: 255 if v > CHANGED_PIXEL_THRESHOLD else 0)
    bbox = mask.getbbox()

    # Difference panel: changed pixels in red over a faded copy of the capture.
    faded = Image.blend(capture, Image.new("RGB", capture_size, "white"), 0.6)
    heat = Image.composite(Image.new("RGB", capture_size, (230, 30, 30)), faded, mask)
    panels = [_fit(image, PANEL_MAX_SIDE) for image in (capture, resized, heat)]
    height = max(panel.height for panel in panels)
    sheet = Image.new("RGB", (sum(panel.width for panel in panels) + 2 * 8, height), "white")
    x = 0
    for panel in panels:
        sheet.paste(panel, (x, 0))
        x += panel.width + 8
    output_path.parent.mkdir(parents=True, exist_ok=True)
    sheet.save(output_path)

    capture_ratio = capture_size[0] / capture_size[1]
    pasted_ratio = pasted_size[0] / pasted_size[1]
    return {
        "capture_size": list(capture_size),
        "pasted_size": list(pasted_size),
        "resized_pasted_to_capture_size": pasted_size != capture_size,
        "aspect_ratio_differs": abs(capture_ratio - pasted_ratio) > 0.01,
        "similarity_percent": round((1 - mean_diff) * 100, 1),
        "changed_pixels_percent": round(changed / total * 100, 1),
        "changed_region": (
            {"left": bbox[0], "top": bbox[1], "right": bbox[2], "bottom": bbox[3]} if bbox else None
        ),
        "comparison_image": "left: DAZ capture, middle: pasted image, right: changed pixels in red",
    }


def _data_url(path: Path) -> str:
    return "data:image/png;base64," + base64.b64encode(path.read_bytes()).decode("ascii")


def vision_compare(capture_path: Path, pasted_path: Path) -> dict:
    """Ask a LocalAI vision model to describe the differences; skipped when none is configured."""
    if not VISION_MODEL:
        return {
            "available": False,
            "reason": "No vision model is configured (set COCO_VISION_MODEL to a LocalAI model that accepts images).",
        }
    payload = {
        "model": VISION_MODEL,
        "messages": [
            {
                "role": "user",
                "content": [
                    {"type": "text", "text": VISION_PROMPT},
                    {"type": "image_url", "image_url": {"url": _data_url(capture_path)}},
                    {"type": "image_url", "image_url": {"url": _data_url(pasted_path)}},
                ],
            }
        ],
    }
    try:
        response = requests.post(LOCALAI_URL, json=payload, timeout=VISION_TIMEOUT_SECONDS)
        response.raise_for_status()
        content = response.json()["choices"][0]["message"]["content"]
    except (requests.RequestException, ValueError, KeyError, IndexError, TypeError) as error:
        return {"available": False, "model": VISION_MODEL, "reason": f"Vision model request failed: {error}"}
    return {"available": True, "model": VISION_MODEL, "description": (content or "").strip()}


def generated_url(path: Path) -> str:
    return f"/api/generated?path=generated/{path.name}"


def compare_with_daz_capture(args: dict, execute_script) -> dict:
    pasted = resolve_uploaded_image(args.get("image_path"))
    compare_id = uuid.uuid4().hex[:12]
    capture = capture_daz_viewport(execute_script, compare_id)
    output = GENERATED_DIR / f"daz_compare_{compare_id}.png"
    return {
        "success": True,
        "pasted_image": str(pasted),
        "capture_image_url": generated_url(capture),
        "image_url": generated_url(output),
        "pixel": pixel_compare(capture, pasted, output),
        "vision": vision_compare(capture, pasted),
    }

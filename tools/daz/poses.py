"""Named pose presets (bone rotations measured in DAZ Studio), used by pose_from_description.

The script is built here, so the model never writes pose DazScript itself.
"""

import json
import math
import re

# Values measured on Genesis 8 Female in DAZ Studio (2026-11-29): left hand reaches the right
# upper arm, the right forearm lies in front of the left one. Genesis 8 / 8.1 / 3 share these bone names.
POSE_PRESETS = {
    "arms_crossed": {
        "label": "腕組み",
        "rotations": [
            {"bone": "lShldrBend", "axis": "z", "value": -40},
            {"bone": "lShldrBend", "axis": "y", "value": -24},
            {"bone": "lShldrTwist", "axis": "x", "value": 80},
            {"bone": "lForearmBend", "axis": "y", "value": -80},
            {"bone": "lHand", "axis": "z", "value": -25},
            {"bone": "rShldrBend", "axis": "z", "value": 38},
            {"bone": "rShldrBend", "axis": "y", "value": 40},
            {"bone": "rShldrTwist", "axis": "x", "value": 75},
            {"bone": "rForearmBend", "axis": "y", "value": 72},
            {"bone": "rHand", "axis": "z", "value": 25},
        ],
    },
}

_BONE_NAME = re.compile(r"^[A-Za-z0-9_.\-]+$")

_SCRIPT = """(function(){
  var FIGURE = %(figure)s;
  var ROT = %(rotations)s;
  function isMain(n){ return n && n.inherits("DzFigure") && !(n.getFollowTarget && n.getFollowTarget()); }
  var fig = null;
  if (FIGURE) {
    fig = Scene.findNodeByLabel(FIGURE);
    if (fig && !fig.inherits("DzSkeleton")) fig = null;
  }
  if (!fig) {
    var sel = Scene.getPrimarySelection();
    if (sel && sel.inherits("DzBone")) sel = sel.getSkeleton();
    if (isMain(sel)) fig = sel;
  }
  if (!fig) {
    var found = [];
    for (var i = 0; i < Scene.getNumNodes(); i++) { var n = Scene.getNode(i); if (isMain(n)) found.push(n); }
    if (found.length != 1) throw new Error((FIGURE ? "Figure not found: " + FIGURE + ". " : "") + found.length + " figures in the scene; pass figure (label) to choose one");
    fig = found[0];
  }
  var applied = [], missing = [];
  for (var j = 0; j < ROT.length; j++) {
    var r = ROT[j];
    var b = fig.findBone(r.bone);
    var c = !b ? null : r.axis == "x" ? b.getXRotControl() : r.axis == "y" ? b.getYRotControl() : b.getZRotControl();
    if (!c) { missing.push(r.bone); continue; }
    c.setValue(r.value);
    applied.push({bone: r.bone, axis: r.axis, value: c.getValue()});
  }
  if (!applied.length) throw new Error("None of the bones exist on " + fig.getLabel() + ": " + missing.join(", "));
  return {figure: fig.getLabel(), applied: applied, missing: missing};
})()"""


def _rotation(item) -> dict:
    if not isinstance(item, dict):
        raise ValueError("Each rotation must be an object {bone, axis, value}")
    bone, axis, value = item.get("bone"), item.get("axis"), item.get("value")
    if not isinstance(bone, str) or not _BONE_NAME.match(bone):
        raise ValueError(f"Invalid bone name: {bone!r} (use the internal name, e.g. lForearmBend)")
    if axis not in ("x", "y", "z"):
        raise ValueError(f"axis for {bone} must be x, y or z")
    if isinstance(value, bool) or not isinstance(value, (int, float)) or not math.isfinite(value) or abs(value) > 360:
        raise ValueError(f"value for {bone} must be degrees between -360 and 360")
    return {"bone": bone, "axis": axis, "value": value}


def build_pose_script(figure=None, preset=None, rotations=None) -> str:
    items = []
    if preset is not None:
        if preset not in POSE_PRESETS:
            raise ValueError(f"Unknown preset {preset!r}; available: {', '.join(sorted(POSE_PRESETS))}")
        items.extend(POSE_PRESETS[preset]["rotations"])
    if rotations is not None:
        if not isinstance(rotations, list):
            raise ValueError("rotations must be a list")
        items.extend(_rotation(item) for item in rotations)
    if not items:
        raise ValueError("Pass a preset or rotations")
    if figure is not None and (not isinstance(figure, str) or not figure.strip()):
        raise ValueError("figure must be the figure's label")
    return _SCRIPT % {
        "figure": json.dumps(figure.strip() if figure else None, ensure_ascii=False),
        "rotations": json.dumps(items),
    }

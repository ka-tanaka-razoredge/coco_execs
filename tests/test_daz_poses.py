import json
import re
import unittest
from unittest.mock import patch

import coco
from tools.daz import agent
from tools.daz.pose_fit import POSE_TEXT_TOOL_NAME, propose_pose_from_description
from tools.daz.poses import POSE_PRESETS, build_pose_script


def rotations_of(script: str) -> list:
    return json.loads(re.search(r"var ROT = (.*);\n", script).group(1))


def figure_of(script: str):
    return json.loads(re.search(r"var FIGURE = (.*);\n", script).group(1))


def call(name, args, call_id="c1"):
    return {"id": call_id, "type": "function", "function": {"name": name, "arguments": json.dumps(args)}}


def llm_reply(content="", tool_call=None):
    message = {"role": "assistant", "content": content}
    if tool_call:
        message["tool_calls"] = [tool_call]
    return {"choices": [{"message": message}]}


class PosePresetTests(unittest.TestCase):
    def test_arms_crossed_preset_sets_both_arms(self):
        script = build_pose_script(preset="arms_crossed")
        rotations = rotations_of(script)
        self.assertEqual(rotations, POSE_PRESETS["arms_crossed"]["rotations"])
        bones = {r["bone"] for r in rotations}
        self.assertTrue({"lShldrBend", "rShldrBend", "lForearmBend", "rForearmBend"} <= bones)
        self.assertIsNone(figure_of(script))

    def test_figure_and_extra_rotations(self):
        script = build_pose_script(" Genesis 8 Female ", "arms_crossed", [{"bone": "head", "axis": "x", "value": 10}])
        self.assertEqual(figure_of(script), "Genesis 8 Female")
        self.assertEqual(rotations_of(script)[-1], {"bone": "head", "axis": "x", "value": 10})

    def test_invalid_arguments_are_rejected(self):
        for kwargs in [
            {},
            {"preset": "dance"},
            {"rotations": [{"bone": "a\"; Scene.clear(); \"", "axis": "x", "value": 1}]},
            {"rotations": [{"bone": "head", "axis": "w", "value": 1}]},
            {"rotations": [{"bone": "head", "axis": "x", "value": 999}]},
            {"rotations": [{"bone": "head", "axis": "x", "value": "1"}]},
            {"preset": "arms_crossed", "figure": ""},
        ]:
            with self.subTest(kwargs=kwargs), self.assertRaises(ValueError):
                build_pose_script(**kwargs)

    def test_figure_label_is_json_escaped(self):
        script = build_pose_script('A"); Scene.clear(); ("', "arms_crossed")
        self.assertEqual(figure_of(script), 'A"); Scene.clear(); ("')

    def test_unknown_label_falls_back_to_the_only_figure(self):
        script = build_pose_script("G8F", "arms_crossed")
        self.assertIn("if (!fig) {", script)
        self.assertIn('"Figure not found: " + FIGURE', script)

    def test_preset_through_pose_from_description(self):
        proposed = propose_pose_from_description({"preset": "arms_crossed"})
        self.assertIn("腕組み", proposed["summary"])
        self.assertEqual(rotations_of(proposed["script"]), POSE_PRESETS["arms_crossed"]["rotations"])
        with self.assertRaises(ValueError):
            propose_pose_from_description({"preset": "dance"})

    def test_only_one_pose_tool_for_words(self):
        names = {t["function"]["name"] for t in agent.DAZ_TOOL_LIST}
        self.assertNotIn("pose_daz_figure", names)
        self.assertIn(POSE_TEXT_TOOL_NAME, names)

    def test_preset_waits_for_confirmation_then_runs_with_undo(self):
        pose = call(POSE_TEXT_TOOL_NAME, {"preset": "arms_crossed"})
        with (
            patch("coco.call_llm", side_effect=[llm_reply(tool_call=call("daz", {"request": "x"}))]),
            patch("tools.daz.agent.call_llm", side_effect=[llm_reply(tool_call=pose)["choices"][0]["message"]]),
            patch("tools.daz.agent.execute_daz_script") as daz,
        ):
            proposed = coco.ask(coco.AskRequest(query="G8Fに腕組みposeをとらせてください"))
        daz.assert_not_called()
        self.assertIn("lForearmBend", proposed["confirmation"]["script"])

        result = {"figure": "Genesis 8 Female", "applied": [], "missing": []}
        with (
            patch("tools.daz.agent.call_llm", side_effect=[llm_reply("腕組みにしました")["choices"][0]["message"]]),
            patch("tools.daz.agent.execute_daz_script", return_value={"success": True, "result": result}) as daz,
        ):
            applied = coco.confirm(coco.ConfirmRequest(id=proposed["confirmation"]["id"], approved=True))
        self.assertEqual(applied["answer"], "腕組みにしました")
        self.assertIn("beginUndo()", daz.call_args.args[0])


if __name__ == "__main__":
    unittest.main()

import json
import re
import unittest
from unittest.mock import patch

import coco
from tools.daz import agent
from tools.daz.spheres import SPHERE_TOOL_NAME, build_sphere_marker_script, propose_sphere_markers


def config_of(script: str) -> dict:
    match = re.search(r"var CFG = (.*); // COCO_CONFIG", script)
    return json.loads(match.group(1))


def call(name, args, call_id="c1"):
    return {"id": call_id, "type": "function", "function": {"name": name, "arguments": json.dumps(args)}}


def llm_reply(content="", tool_call=None):
    message = {"role": "assistant", "content": content}
    if tool_call:
        message["tool_calls"] = [tool_call]
    return {"choices": [{"message": message}]}


class SphereMarkerTests(unittest.TestCase):
    def test_default_marks_the_four_tm_prefixes_with_their_colours(self):
        config = config_of(build_sphere_marker_script())
        self.assertEqual(config["diameter"], 1.3)
        self.assertEqual(
            [(j["prefix"], j["r"], j["g"], j["b"], j["exact"]) for j in config["jobs"]],
            [
                ("TM_SL", 0, 200, 255, False),
                ("TM_SR", 255, 150, 0, False),
                ("TM_FIN", 255, 220, 0, False),
                ("TM_KNOT", 255, 0, 180, False),
            ],
        )

    def test_custom_targets_and_diameter_replace_only_the_config_line(self):
        default = build_sphere_marker_script()
        script = build_sphere_marker_script([{"prefix": "TM_SL3", "exact": True, "color": [1, 2, 3]}], 2)
        self.assertEqual(
            config_of(script),
            {"diameter": 2.0, "jobs": [{"prefix": "TM_SL3", "r": 1, "g": 2, "b": 3, "exact": True}]},
        )
        strip = lambda s: re.sub(r"var CFG = .*// COCO_CONFIG", "", s)
        self.assertEqual(strip(script), strip(default))
        self.assertTrue(script.rstrip().endswith("})()"))

    def test_invalid_arguments_are_rejected(self):
        for targets, diameter in [
            ([{"prefix": ""}], None),
            ([{"prefix": "A", "color": [0, 0, 256]}], None),
            ([{"prefix": "A", "color": [0, 0]}], None),
            ([], None),
            (None, 0),
            (None, "1"),
        ]:
            with self.subTest(targets=targets, diameter=diameter), self.assertRaises(ValueError):
                build_sphere_marker_script(targets, diameter)

    def test_prefix_is_json_escaped(self):
        script = build_sphere_marker_script([{"prefix": 'A"; Scene.clear(); "'}])
        self.assertEqual(config_of(script)["jobs"][0]["prefix"], 'A"; Scene.clear(); "')

    def test_summary_names_targets(self):
        proposed = propose_sphere_markers({"targets": [{"prefix": "TM_SL3", "exact": True}]})
        self.assertIn("TM_SL3", proposed["summary"])
        self.assertNotIn("TM_SL3*", proposed["summary"])
        self.assertIn("1.3cm", propose_sphere_markers({})["summary"])

    def test_tool_is_registered(self):
        self.assertIn(SPHERE_TOOL_NAME, agent.DAZ_TOOL_NAMES)
        self.assertIn(SPHERE_TOOL_NAME, agent.DAZ_CHANGE_TOOLS)

    def test_sphere_tool_waits_for_confirmation_then_runs_with_undo(self):
        sphere = call(SPHERE_TOOL_NAME, {})
        with (
            patch("coco.call_llm", side_effect=[llm_reply(tool_call=call("daz", {"request": "x"}))]),
            patch("tools.daz.agent.call_llm", side_effect=[llm_reply(tool_call=sphere)["choices"][0]["message"]]),
            patch("tools.daz.agent.execute_daz_script") as daz,
        ):
            proposed = coco.ask(coco.AskRequest(query="TM の球Nodeを作って"))
        daz.assert_not_called()
        confirmation = proposed["confirmation"]
        self.assertIn("TM_KNOT", confirmation["script"])

        result = {"diameter": 1.3, "jobs": [{"prefix": "TM_SL", "done": 4, "maxPosDelta": 0}]}
        with (
            patch("tools.daz.agent.call_llm", side_effect=[llm_reply("4 個付けました")["choices"][0]["message"]]),
            patch("tools.daz.agent.execute_daz_script", return_value={"success": True, "result": result}) as daz,
        ):
            applied = coco.confirm(coco.ConfirmRequest(id=confirmation["id"], approved=True))
        self.assertEqual(applied["answer"], "4 個付けました")
        daz.assert_called_once()
        self.assertIn("beginUndo()", daz.call_args.args[0])


if __name__ == "__main__":
    unittest.main()

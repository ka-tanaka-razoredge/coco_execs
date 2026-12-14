import json
import math
import re
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

import coco
from tools.daz import agent, pose_fit
from tools.daz.pose_fit import (
    POSE_DOCUMENT_TOOL_NAME,
    POSE_IMAGE_TOOL_NAME,
    POSE_TEXT_TOOL_NAME,
    build_fit_script,
    landmarks_to_targets,
    parse_direction,
    propose_pose_from_description,
)


def mediapipe_person(yaw_degrees=0.0):
    """33 world landmarks of a person facing the camera (MediaPipe: x right, y down, z away),
    left arm straight out to the side, right arm hanging, left knee raised forward."""
    p = [[0.0, 0.0, 0.0] for _ in range(33)]
    # Person faces the camera (-z), so the person's left is +x.
    p[11], p[12] = [0.2, -0.5, 0], [-0.2, -0.5, 0]  # shoulders
    p[23], p[24] = [0.1, 0, 0], [-0.1, 0, 0]  # hips
    p[13], p[15] = [0.5, -0.5, 0], [0.8, -0.5, 0]  # left elbow, wrist: out to the side
    p[14], p[16] = [-0.2, -0.2, 0], [-0.2, 0.1, 0]  # right arm down
    p[25], p[27] = [0.1, 0, -0.4], [0.1, 0.4, -0.4]  # left thigh forward, shin down
    p[26], p[28] = [-0.1, 0.4, 0], [-0.1, 0.8, 0]
    p[7], p[8] = [0.07, -0.7, 0.05], [-0.07, -0.7, 0.05]  # ears
    p[2], p[5] = [0.03, -0.72, -0.05], [-0.03, -0.72, -0.05]  # eyes, in front
    a = math.radians(yaw_degrees)
    return [[x * math.cos(a) + z * math.sin(a), y, -x * math.sin(a) + z * math.cos(a)] for x, y, z in p]


def config_of(script):
    return json.loads(re.search(r"var CFG = (.*); // COCO_CONFIG", script).group(1))


def call(name, args, call_id="c1"):
    return {"id": call_id, "type": "function", "function": {"name": name, "arguments": json.dumps(args)}}


def llm_reply(content="", tool_call=None):
    message = {"role": "assistant", "content": content}
    if tool_call:
        message["tool_calls"] = [tool_call]
    return {"choices": [{"message": message}]}


class LandmarkTests(unittest.TestCase):
    def assertDirection(self, got, expected):
        for g, e in zip(got, expected):
            self.assertAlmostEqual(g, e, places=2)

    def test_landmarks_become_body_frame_directions(self):
        t = landmarks_to_targets(mediapipe_person())
        self.assertDirection(t["upper_arm_l"], [1, 0, 0])  # out to the figure's left
        self.assertDirection(t["forearm_l"], [1, 0, 0])
        self.assertDirection(t["upper_arm_r"], [0, -1, 0])  # down
        self.assertDirection(t["thigh_l"], [0, 0, 1])  # forward
        self.assertDirection(t["shin_l"], [0, -1, 0])
        self.assertGreater(t["head"][2], 0.9)  # face forward

    def test_result_does_not_depend_on_camera_angle(self):
        front = landmarks_to_targets(mediapipe_person())
        turned = landmarks_to_targets(mediapipe_person(70))
        for name in front:
            self.assertDirection(turned[name], front[name])

    def test_hidden_landmarks_are_skipped(self):
        visibility = [1.0] * 33
        visibility[15] = 0.1  # left wrist hidden
        t = landmarks_to_targets(mediapipe_person(), visibility)
        self.assertNotIn("forearm_l", t)
        self.assertIn("upper_arm_l", t)


class DescriptionTests(unittest.TestCase):
    def test_direction_words(self):
        self.assertEqual(parse_direction("upper_arm_l", "out"), [1, 0, 0])
        self.assertEqual(parse_direction("upper_arm_r", "out"), [-1, 0, 0])
        self.assertEqual(parse_direction("forearm_r", "in"), [1, 0, 0])
        self.assertEqual(parse_direction("thigh_l", "前 下"), [0, -0.707, 0.707])
        self.assertEqual(parse_direction("head", [0, 0, 2]), [0, 0, 1])
        for bad in ["sideways-ish", "up down", "", [1, 2]]:
            with self.subTest(bad=bad), self.assertRaises(ValueError):
                parse_direction("upper_arm_l", bad)

    def test_build_script_embeds_targets(self):
        script = build_fit_script({"head": [0, 0, 1]}, "Genesis 8 Female")
        self.assertEqual(config_of(script), {"figure": "Genesis 8 Female", "targets": {"head": [0, 0, 1]}})
        with self.assertRaises(ValueError):
            build_fit_script({"tail": [0, 0, 1]})

    def test_segments_as_json_string(self):
        proposed = propose_pose_from_description({"segments": '{"upper_arm_l": "up"}'})
        self.assertEqual(config_of(proposed["script"])["targets"], {"upper_arm_l": [0, 1, 0]})


class DocumentAndImageTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.uploads = Path(self.temp.name) / "uploads"
        self.uploads.mkdir()
        patcher = patch.object(pose_fit, "UPLOADS_DIR", self.uploads)
        patcher.start()
        self.addCleanup(patcher.stop)
        self.addCleanup(self.temp.cleanup)

    def test_reads_text_document_in_uploads_only(self):
        doc = self.uploads / "pose.txt"
        doc.write_text("右腕を前に伸ばす", encoding="utf-8")
        self.assertEqual(pose_fit.read_pose_document({"document_path": str(doc)})["text"], "右腕を前に伸ばす")
        outside = Path(self.temp.name) / "secret.txt"
        outside.write_text("x", encoding="utf-8")
        with self.assertRaises(ValueError):
            pose_fit.read_pose_document({"document_path": str(outside)})

    def test_image_uses_estimated_landmarks(self):
        image = self.uploads / "photo.png"
        image.write_bytes(b"png")
        with patch.object(pose_fit, "estimate_landmarks", return_value=(mediapipe_person(), [1.0] * 33)):
            proposed = pose_fit.propose_pose_from_image({"image_path": str(image)})
        self.assertEqual(set(config_of(proposed["script"])["targets"]), set(pose_fit.SEGMENTS))
        self.assertIn("写真", proposed["summary"])


class FlowTests(unittest.TestCase):
    def test_tools_are_registered(self):
        for name in (POSE_IMAGE_TOOL_NAME, POSE_TEXT_TOOL_NAME, POSE_DOCUMENT_TOOL_NAME):
            self.assertIn(name, agent.DAZ_TOOL_NAMES)
        self.assertIn(POSE_IMAGE_TOOL_NAME, agent.DAZ_CHANGE_TOOLS)
        self.assertIn(POSE_TEXT_TOOL_NAME, agent.DAZ_CHANGE_TOOLS)
        self.assertNotIn(POSE_DOCUMENT_TOOL_NAME, agent.DAZ_CHANGE_TOOLS)

    def test_no_person_message_is_the_answer_without_asking_the_llm_again(self):
        from tools.daz.errors import DazUserMessage

        tool_call = call(POSE_IMAGE_TOOL_NAME, {"image_path": "/x/uploads/a.png"})
        with (
            patch("coco.retrieve_knowledge", return_value=[]),
            patch("coco.call_llm", side_effect=[llm_reply(tool_call=call("daz", {"request": "x"}))]),
            patch("tools.daz.agent.call_llm", side_effect=[llm_reply(tool_call=tool_call)["choices"][0]["message"]]) as llm,
            patch.dict(agent.DAZ_TOOL_HANDLERS, {POSE_IMAGE_TOOL_NAME: lambda args: (_ for _ in ()).throw(DazUserMessage("人物を検出できませんでした"))}),
        ):
            result = coco.ask(coco.AskRequest(query="このポーズにして"))
        self.assertEqual(result["answer"], "人物を検出できませんでした")
        self.assertEqual(llm.call_count, 1)

    def test_description_waits_for_confirmation(self):
        tool_call = call(POSE_TEXT_TOOL_NAME, {"segments": {"upper_arm_l": "up", "upper_arm_r": "up"}})
        with (
            patch("coco.retrieve_knowledge", return_value=[]),
            patch("coco.call_llm", side_effect=[llm_reply(tool_call=call("daz", {"request": "x"}))]),
            patch("tools.daz.agent.call_llm", side_effect=[llm_reply(tool_call=tool_call)["choices"][0]["message"]]),
            patch("tools.daz.agent.execute_daz_script") as daz,
        ):
            proposed = coco.ask(coco.AskRequest(query="両腕を上げて"))
        daz.assert_not_called()
        self.assertIn("upper_arm_r", proposed["confirmation"]["script"])


if __name__ == "__main__":
    unittest.main()

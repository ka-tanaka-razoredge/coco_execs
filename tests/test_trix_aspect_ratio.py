import json
import sys
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

import coco
from PIL import Image
from tools.trix import agent as trix_agent
from tools.trix.tools import aspect_ratio, nearest_aspect_ratio


class AspectRatioTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.uploads = Path(self.temp.name) / "uploads"
        self.uploads.mkdir()
        patcher = patch.object(aspect_ratio, "UPLOADS_DIR", self.uploads)
        patcher.start()
        self.addCleanup(patcher.stop)
        self.addCleanup(self.temp.cleanup)

    def test_reads_image_dimensions_and_reduced_ratio(self):
        image_path = self.uploads / "photo.png"
        Image.new("RGB", (1920, 1080)).save(image_path)

        result = aspect_ratio.get_media_aspect_ratio({"media_path": str(image_path)})

        self.assertEqual(
            result,
            {
                "file": "photo.png",
                "media_type": "image",
                "width": 1920,
                "height": 1080,
                "aspect_ratio": "16:9",
                "ratio": 1.777778,
            },
        )

    def test_applies_exif_orientation_to_image_dimensions(self):
        image_path = self.uploads / "rotated.jpg"
        image = Image.new("RGB", (2, 3))
        exif = Image.Exif()
        exif[274] = 6
        image.save(image_path, exif=exif)

        result = aspect_ratio.get_media_aspect_ratio({"media_path": str(image_path)})

        self.assertEqual((result["width"], result["height"], result["aspect_ratio"]), (3, 2, "3:2"))

    def test_reads_video_dimensions_and_rotation(self):
        video_path = self.uploads / "clip.mp4"
        video_path.touch()
        probe_result = SimpleNamespace(
            returncode=0,
            stdout=json.dumps(
                {
                    "streams": [
                        {
                            "width": 720,
                            "height": 576,
                            "display_aspect_ratio": "16:9",
                            "side_data_list": [{"rotation": -90}],
                        }
                    ]
                }
            ),
            stderr="",
        )
        with (
            patch.object(aspect_ratio.shutil, "which", return_value="ffprobe"),
            patch.object(aspect_ratio.subprocess, "run", return_value=probe_result) as run,
        ):
            result = aspect_ratio.get_media_aspect_ratio({"media_path": str(video_path)})

        self.assertEqual(
            (result["media_type"], result["width"], result["height"], result["aspect_ratio"], result["ratio"]),
            ("video", 576, 720, "9:16", 0.5625),
        )
        self.assertEqual(run.call_args.kwargs["timeout"], aspect_ratio.VIDEO_PROBE_TIMEOUT_SECONDS)

    def test_reads_video_dimensions_with_opencv_when_ffprobe_is_unavailable(self):
        video_path = self.uploads / "clip.mov"
        video_path.touch()
        properties = {1: 720, 2: 576, 3: 0, 4: 90}
        capture = SimpleNamespace(
            isOpened=lambda: True,
            set=lambda *_: True,
            get=lambda prop: properties[prop],
            release=lambda: None,
        )
        fake_cv2 = SimpleNamespace(
            VideoCapture=lambda _: capture,
            CAP_PROP_FRAME_WIDTH=1,
            CAP_PROP_FRAME_HEIGHT=2,
            CAP_PROP_ORIENTATION_AUTO=3,
            CAP_PROP_ORIENTATION_META=4,
        )
        with (
            patch.object(aspect_ratio.shutil, "which", return_value=None),
            patch.dict(sys.modules, {"cv2": fake_cv2}),
        ):
            result = aspect_ratio.get_media_aspect_ratio({"media_path": str(video_path)})

        self.assertEqual(
            (result["width"], result["height"], result["aspect_ratio"], result["ratio"]),
            (576, 720, "4:5", 0.8),
        )

    def test_only_reads_files_in_uploads(self):
        outside = Path(self.temp.name) / "private.png"
        Image.new("RGB", (1, 1)).save(outside)

        with self.assertRaises(PermissionError):
            aspect_ratio.get_media_aspect_ratio({"media_path": str(outside)})
        with self.assertRaises(FileNotFoundError):
            aspect_ratio.get_media_aspect_ratio({"media_path": str(self.uploads / "missing.png")})

    def test_tool_is_available_in_coco(self):
        self.assertIn(trix_agent.TRIX_AGENT_TOOL, coco.LLM_TOOL_LIST)
        self.assertIn(trix_agent.TRIX_AGENT_TOOL_NAME, coco.ANSWERING_AGENTS)
        self.assertIn(trix_agent.TRIX_AGENT_TOOL_NAME, coco.COCO_DIRECT_AGENTS)
        self.assertNotIn(aspect_ratio.ASPECT_RATIO_TOOL, coco.LLM_TOOL_LIST)
        self.assertNotIn("get_media_aspect_ratio", coco.TOOL_HANDLERS)
        handler = coco.TOOL_HANDLERS[trix_agent.TRIX_AGENT_TOOL_NAME]
        result = {"tool": "trix", "answer": "result"}
        with patch.object(coco, "run_trix", return_value=result) as run:
            self.assertIs(handler({"request": "check this file"}), result)
        run.assert_called_once_with("check this file")

    def test_agent_calls_aspect_ratio_tool_and_formats_the_result(self):
        llm_message = {
            "tool_calls": [
                {
                    "id": "call-1",
                    "function": {
                        "name": aspect_ratio.ASPECT_RATIO_TOOL["function"]["name"],
                        "arguments": json.dumps({"media_path": "/uploads/photo.png"}),
                    },
                }
            ]
        }
        tool_result = {
            "file": "photo.png",
            "media_type": "image",
            "width": 1920,
            "height": 1080,
            "aspect_ratio": "16:9",
            "ratio": 1.777778,
        }
        with (
            patch.dict("os.environ", {"TRIX_MODE": "workflow"}),
            patch.object(trix_agent, "call_llm", return_value=llm_message) as call_llm,
            patch.dict(trix_agent.TRIX_OWN_TOOL_HANDLERS, {"get_media_aspect_ratio": lambda _: tool_result}),
        ):
            result = trix_agent.run_trix("添付画像の縦横比を教えて")

        call_llm.assert_called_once()
        self.assertEqual(call_llm.call_args.kwargs["tools"], [aspect_ratio.ASPECT_RATIO_TOOL])
        self.assertEqual(result["tool_results"][0], tool_result)
        self.assertEqual(result["tool_result"]["nearest_aspect_ratio"], "16:9")
        self.assertIn("16:9", result["answer"])
        self.assertIn("1.77778", result["answer"])

    def test_agent_mode_lets_the_llm_chain_both_tools(self):
        media_call = {
            "tool_calls": [
                {
                    "id": "call-1",
                    "function": {
                        "name": "get_media_aspect_ratio",
                        "arguments": json.dumps({"media_path": "/uploads/photo.png"}),
                    },
                }
            ]
        }
        nearest_call = {
            "tool_calls": [
                {
                    "id": "call-2",
                    "function": {"name": "get_nearest_aspect_ratio", "arguments": json.dumps({"ratio": 1.776133})},
                }
            ]
        }
        final_answer = {"content": "1920:1081 で、最も近いのは 16:9 です。"}
        tool_result = {
            "file": "photo.png",
            "media_type": "image",
            "width": 1920,
            "height": 1081,
            "aspect_ratio": "1920:1081",
            "ratio": 1.776133,
        }
        with (
            patch.dict("os.environ", {"TRIX_MODE": "agent"}),
            patch.object(trix_agent, "call_llm", side_effect=[media_call, nearest_call, final_answer]) as call_llm,
            patch.dict(trix_agent.TRIX_OWN_TOOL_HANDLERS, {"get_media_aspect_ratio": lambda _: tool_result}),
        ):
            result = trix_agent.run_trix("添付画像の縦横比を教えて")

        self.assertEqual(call_llm.call_count, 3)
        last_messages = call_llm.call_args.args[0]
        self.assertEqual(
            [message["role"] for message in last_messages],
            ["system", "user", "assistant", "tool", "assistant", "tool"],
        )
        self.assertEqual(result["tool_results"][0], tool_result)
        self.assertEqual(result["tool_result"]["nearest_aspect_ratio"], "16:9")
        self.assertEqual(result["answer"], final_answer["content"])


class NearestAspectRatioTests(unittest.TestCase):
    def test_picks_the_closest_preset_on_a_log_scale(self):
        cases = {
            1920 / 1081: "16:9",
            1080 / 1920: "9:16",
            1.0: "1:1",
            1200 / 1500: "4:5",
            3000 / 2000: "3:2",
            1024 / 768: "4:3",
        }
        for ratio, expected in cases.items():
            with self.subTest(ratio=ratio):
                result = nearest_aspect_ratio.get_nearest_aspect_ratio({"ratio": ratio})
                self.assertEqual(result["nearest_aspect_ratio"], expected)

    def test_rejects_invalid_ratios(self):
        for raw in (None, "abc", 0, -1.5, float("inf")):
            with self.subTest(raw=raw), self.assertRaises(ValueError):
                nearest_aspect_ratio.get_nearest_aspect_ratio({"ratio": raw})


class ConfigurationTests(unittest.TestCase):
    def test_reads_configuration_files_recursively(self):
        with tempfile.TemporaryDirectory() as temporary_directory:
            configurations = Path(temporary_directory)
            nested_file = configurations / "knowledge" / "tree" / "entry.yaml"
            nested_file.parent.mkdir(parents=True)
            nested_file.write_text("root:\n  - nested AACD node\n", encoding="utf-8")
            (configurations / "README.md").write_text("skip this file", encoding="utf-8")

            with patch.object(trix_agent, "CONFIGURATIONS_DIR", configurations):
                prompt = trix_agent.build_system_prompt()

        self.assertIn("knowledge/tree/entry.yaml", prompt)
        self.assertIn("nested AACD node", prompt)
        self.assertNotIn("skip this file", prompt)

    def test_workflow_files_are_only_in_the_agent_mode_prompt(self):
        with tempfile.TemporaryDirectory() as temporary_directory:
            configurations = Path(temporary_directory)
            (configurations / "knowledge").mkdir()
            (configurations / "knowledge" / "entry.md").write_text("shared knowledge", encoding="utf-8")
            (configurations / "workflows").mkdir()
            (configurations / "workflows" / "steps.md").write_text("agent steps", encoding="utf-8")

            with patch.object(trix_agent, "CONFIGURATIONS_DIR", configurations):
                workflow_prompt = trix_agent.build_system_prompt()
                agent_prompt = trix_agent.build_system_prompt(include_workflows=True)

        self.assertIn("shared knowledge", workflow_prompt)
        self.assertNotIn("agent steps", workflow_prompt)
        self.assertIn("shared knowledge", agent_prompt)
        self.assertIn("workflows/steps.md", agent_prompt)
        self.assertIn("agent steps", agent_prompt)


if __name__ == "__main__":
    unittest.main()

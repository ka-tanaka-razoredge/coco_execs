import tempfile
import unittest
from pathlib import Path
from unittest.mock import MagicMock, patch

from PIL import Image

import coco
from tools.daz import agent, compare


class DazCompareTests(unittest.TestCase):
    def setUp(self):
        self._temp = tempfile.TemporaryDirectory()
        root = Path(self._temp.name)
        self.uploads = root / "uploads"
        self.generated = root / "generated"
        self.daz_temp = root / "daz_temp"
        for directory in (self.uploads, self.generated, self.daz_temp):
            directory.mkdir()
        for name, value in (("UPLOADS_DIR", self.uploads), ("GENERATED_DIR", self.generated), ("VISION_MODEL", "")):
            patcher = patch.object(compare, name, value)
            patcher.start()
            self.addCleanup(patcher.stop)

    def tearDown(self):
        self._temp.cleanup()

    def fake_daz(self, image):
        """Stand-in for execute_daz_script that 'captures' the given image."""

        def execute(script):
            self.assertIn("captureImage", script)
            path = self.daz_temp / "capture.png"
            image.save(path)
            return {"success": True, "result": {"path": str(path), "width": image.width, "height": image.height}}

        return execute

    def upload(self, image, name="pasted.png"):
        path = self.uploads / name
        image.save(path)
        return str(path)

    def test_identical_images_are_fully_similar(self):
        image = Image.new("RGB", (40, 30), (10, 120, 200))
        result = compare.compare_with_daz_capture({"image_path": self.upload(image)}, self.fake_daz(image))

        self.assertEqual(result["pixel"]["similarity_percent"], 100.0)
        self.assertEqual(result["pixel"]["changed_pixels_percent"], 0.0)
        self.assertIsNone(result["pixel"]["changed_region"])
        self.assertFalse(result["vision"]["available"])
        self.assertTrue(result["image_url"].startswith("/api/generated?path=generated/daz_compare_"))
        self.assertEqual(len(list(self.generated.glob("*.png"))), 2)  # capture + comparison sheet
        self.assertFalse((self.daz_temp / "capture.png").exists())

    def test_reports_changed_region_and_resizes_pasted_image(self):
        capture = Image.new("RGB", (40, 40), "black")
        pasted = Image.new("RGB", (80, 80), "black")
        pasted.paste(Image.new("RGB", (20, 20), "white"), (40, 40))  # bottom-right quarter

        pixel = compare.compare_with_daz_capture({"image_path": self.upload(pasted)}, self.fake_daz(capture))["pixel"]

        self.assertTrue(pixel["resized_pasted_to_capture_size"])
        self.assertFalse(pixel["aspect_ratio_differs"])
        self.assertAlmostEqual(pixel["changed_pixels_percent"], 6.2, delta=1.0)
        region = pixel["changed_region"]
        self.assertGreaterEqual(region["left"], 18)
        self.assertGreaterEqual(region["top"], 18)

    def test_accepts_bare_file_name_of_an_upload(self):
        self.upload(Image.new("RGB", (4, 4)), "abc.png")
        self.assertEqual(compare.resolve_uploaded_image("abc.png"), (self.uploads / "abc.png").resolve())

    def test_rejects_files_outside_uploads(self):
        outside = Path(self._temp.name) / "secret.png"
        Image.new("RGB", (4, 4)).save(outside)
        with self.assertRaises(PermissionError):
            compare.resolve_uploaded_image(str(outside))
        with self.assertRaises(FileNotFoundError):
            compare.resolve_uploaded_image("missing.png")
        with self.assertRaises(ValueError):
            compare.resolve_uploaded_image("")

    @unittest.skipIf(compare.os.name == "nt", "WSL path mapping")
    def test_maps_windows_temp_path_to_wsl(self):
        self.assertEqual(
            compare.to_local_path(r"C:\Users\me\AppData\Local\Temp/DAZ 3D/x.png"),
            Path("/mnt/c/Users/me/AppData/Local/Temp/DAZ 3D/x.png"),
        )
        self.assertEqual(compare.to_local_path("/tmp/x.png"), Path("/tmp/x.png"))

    @patch("tools.daz.compare.requests.post")
    def test_vision_model_receives_both_images(self, post):
        post.return_value = MagicMock(
            raise_for_status=lambda: None,
            json=lambda: {"choices": [{"message": {"content": " ポーズが違う "}}]},
        )
        image = Image.new("RGB", (8, 8))
        with patch.object(compare, "VISION_MODEL", "qwen2-vl"):
            vision = compare.compare_with_daz_capture({"image_path": self.upload(image)}, self.fake_daz(image))["vision"]

        self.assertEqual(vision, {"available": True, "model": "qwen2-vl", "description": "ポーズが違う"})
        content = post.call_args.kwargs["json"]["messages"][0]["content"]
        self.assertEqual([part["type"] for part in content], ["text", "image_url", "image_url"])

    def test_tool_is_registered_and_response_carries_image(self):
        self.assertIn("compare_with_daz_capture", agent.DAZ_TOOL_NAMES)
        self.assertIn("compare_with_daz_capture", agent.DAZ_TOOL_HANDLERS)
        response = agent._daz_response("ok", [{"image_url": "/api/generated?path=generated/a.png"}])
        self.assertEqual(response["imageUrl"], "/api/generated?path=generated/a.png")


if __name__ == "__main__":
    unittest.main()

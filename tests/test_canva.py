import json
import tempfile
import time
import unittest
from pathlib import Path
from unittest.mock import MagicMock, patch
from urllib.parse import parse_qs, urlparse


import coco
from tools.vendors.canva import agent as canva

ENV = {"CANVA_CLIENT_ID": "cid", "CANVA_CLIENT_SECRET": "secret"}


def _response(status: int, body: dict | None = None) -> MagicMock:
    response = MagicMock()
    response.status_code = status
    response.json.return_value = body or {}
    response.text = json.dumps(body or {})
    return response


class CanvaTests(unittest.TestCase):
    def setUp(self) -> None:
        self.tmp = tempfile.TemporaryDirectory()
        self.token_path = Path(self.tmp.name) / ".canva_token.json"
        patcher = patch.object(canva, "TOKEN_PATH", self.token_path)
        patcher.start()
        self.addCleanup(patcher.stop)
        self.addCleanup(self.tmp.cleanup)
        env = patch.dict(canva.os.environ, ENV, clear=True)
        env.start()
        self.addCleanup(env.stop)

    def _write_token(self, **overrides) -> None:
        token = {"access_token": "at", "refresh_token": "rt", "expires_at": time.time() + 3600}
        token.update(overrides)
        self.token_path.write_text(json.dumps(token))

    def test_registered(self) -> None:
        # REST 版は CANVA_REST_ENABLED のときだけ Coco に登録される
        names = [tool["function"]["name"] for tool in coco.LLM_TOOL_LIST]
        sources = [doc["_source"] for doc in coco.load_local_knowledge()]
        for name in canva.CANVA_TOOL_NAMES:
            self.assertEqual(names.count(name), 1 if coco.CANVA_REST_ENABLED else 0)
            self.assertEqual(name in coco.TOOL_HANDLERS, coco.CANVA_REST_ENABLED)
        self.assertEqual(
            "tools/vendors/canva/knowledge/canva.yaml" in sources, coco.CANVA_REST_ENABLED
        )

    def test_authorize_url_uses_pkce_and_redirect(self) -> None:
        url = canva.build_authorize_url()
        query = parse_qs(urlparse(url).query)
        self.assertEqual(query["client_id"], ["cid"])
        self.assertEqual(query["redirect_uri"], ["http://127.0.0.1:8616/canva/oauth/callback"])
        self.assertEqual(query["code_challenge_method"], ["s256"])
        self.assertIn(query["state"][0], canva._pending_states)

    def test_exchange_code_saves_token(self) -> None:
        url = canva.build_authorize_url()
        state = parse_qs(urlparse(url).query)["state"][0]
        with patch.object(
            canva.requests, "post", return_value=_response(200, {"access_token": "a", "refresh_token": "r", "expires_in": 14400})
        ) as post:
            canva.exchange_code("code1", state)
        data = post.call_args.kwargs["data"]
        self.assertEqual((data["grant_type"], data["code"]), ("authorization_code", "code1"))
        self.assertIn("code_verifier", data)
        self.assertTrue(post.call_args.kwargs["headers"]["Authorization"].startswith("Basic "))
        self.assertEqual(json.loads(self.token_path.read_text())["access_token"], "a")
        # state は 1 回限り
        with self.assertRaises(canva.CanvaAuthError):
            canva.exchange_code("code1", state)

    def test_expired_token_is_refreshed(self) -> None:
        self._write_token(expires_at=0)
        with patch.object(
            canva.requests, "post", return_value=_response(200, {"access_token": "new", "refresh_token": "rt2", "expires_in": 14400})
        ) as post:
            self.assertEqual(canva.get_access_token(), "new")
        self.assertEqual(post.call_args.kwargs["data"]["refresh_token"], "rt")
        self.assertEqual(json.loads(self.token_path.read_text())["refresh_token"], "rt2")

    def test_not_connected_returns_hint(self) -> None:
        result = canva.list_designs()
        self.assertIn("not connected", result["error"])
        self.assertIn("/canva/oauth/start", result["hint"])

    def test_list_designs(self) -> None:
        self._write_token()
        body = {"items": [{"id": "DAF1", "title": "t", "urls": {"edit_url": "e", "view_url": "v"}}]}
        with patch.object(canva.requests, "request", return_value=_response(200, body)) as request:
            result = canva.list_designs("poster")
        self.assertEqual(request.call_args.kwargs["params"], {"query": "poster"})
        self.assertEqual(request.call_args.kwargs["headers"]["Authorization"], "Bearer at")
        self.assertEqual(result["designs"][0]["id"], "DAF1")

    def test_create_design_validates_type(self) -> None:
        self._write_token()
        self.assertIn("hint", canva.create_design("x", "poster"))

    def test_upload_rejects_outside_allowed_dirs(self) -> None:
        self._write_token()
        result = canva.upload_asset("/etc/passwd")
        self.assertIn("generated/", result["hint"])

    def test_oauth_routes(self) -> None:
        response = coco.canva_oauth_start()
        self.assertEqual(response.status_code, 307)
        self.assertTrue(response.headers["location"].startswith(canva.AUTHORIZE_URL))
        self.assertEqual(coco.canva_oauth_callback(code="x", state="bad").status_code, 400)
        self.assertEqual(coco.canva_oauth_callback(error="access_denied").status_code, 400)


if __name__ == "__main__":
    unittest.main()

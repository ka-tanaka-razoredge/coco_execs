"""Hideko を Coco / Miranda を介さずに単体の Web API として動かす。

起動 (coco_execs から):
    python tools/miranda/tools/hideko/server.py        (Miranda / Coco を読み込まない)
    python -m tools.miranda.tools.hideko.server

API:
    POST /hideko  {"text": "<自然言語の説明>"} → generate_discs() の結果 (SailingShip、without_sb なら disc 1つ) を整形 (インデント2) して返す
                  text が null・空文字 (空白だけも含む) でも LLM に送る (default SailingShip が返る想定)
                  text キーは省略されない前提 (省略すると 422)
    GET  /health  → {"status": "ok"}
    失敗: 入力が不正なら 400、LocalAI の失敗などは 502。本文は {"detail": "<理由>"}

環境変数:
    HIDEKO_HOST (既定 127.0.0.1), HIDEKO_PORT (既定 8830)
    HIDEKO_CORS_ORIGINS: ブラウザから呼ぶときに許可するオリジン (カンマ区切り。未指定なら CORS を付けない)
    LOCALAI_URL, HIDEKO_MODEL など: CLI と同じ
公開範囲の制限は Tailscale の ACL で行う (アプリ側では送信元 IP を絞らない)。

規約: こちらが正。CLI (__main__.py) はこのファイルに追従するので、振る舞いを変えたら同じ変更で CLI も合わせる。
"""

import json
import os
import sys

from fastapi import FastAPI, HTTPException, Response
from fastapi.middleware.cors import CORSMiddleware
from pydantic import BaseModel

if __package__:
    from .agent import generate_discs
else:
    # ファイルを直接実行したとき: hideko をトップレベルのパッケージとして読み込み、
    # 親の tools.miranda (MirandaAgent) を import しないようにする
    sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
    from hideko.agent import generate_discs


DEFAULT_HOST = "127.0.0.1"
DEFAULT_PORT = 8830


class HidekoRequest(BaseModel):
    # キーは必須(省略は 422)。値は null も受け付ける
    text: str | None


app = FastAPI(title="Hideko")

_cors_origins = [o.strip() for o in (os.environ.get("HIDEKO_CORS_ORIGINS") or "").split(",") if o.strip()]
if _cors_origins:
    app.add_middleware(
        CORSMiddleware,
        allow_origins=_cors_origins,
        allow_methods=["GET", "POST"],
        allow_headers=["Content-Type"],
    )


@app.get("/health")
def health() -> dict:
    return {"status": "ok"}


@app.post("/hideko")
def create_discs(request: HidekoRequest) -> Response:
    try:
        discs = generate_discs(request.text)
    except ValueError as error:
        raise HTTPException(status_code=400, detail=str(error)) from error
    except RuntimeError as error:
        raise HTTPException(status_code=502, detail=str(error)) from error
    return _json_response(discs)


def _json_response(value) -> Response:
    # CLI と同じく人が読みやすい形 (インデント2、日本語はそのまま) で返す
    return Response(
        content=json.dumps(value, ensure_ascii=False, indent=2) + "\n",
        media_type="application/json",
    )


def main() -> None:
    import uvicorn

    uvicorn.run(
        app,
        host=os.environ.get("HIDEKO_HOST") or DEFAULT_HOST,
        port=int(os.environ.get("HIDEKO_PORT") or DEFAULT_PORT),
    )


if __name__ == "__main__":
    main()

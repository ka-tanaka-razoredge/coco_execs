# Chat UI → coco_execs → LocalAI シーケンス図

対象コード:
- Chat UI: `coco_facade/app/page.js`, `coco_facade/app/api/chat/route.js`, `coco_facade/app/api/confirm/route.js`
- coco_execs: `coco_execs/coco.py` (`/ask`, `/confirm`, `call_llm`, `run_tool_react`, `run_daz_react`)
- LocalAI: `LOCALAI_URL` (既定 `http://localhost:8823/v1/chat/completions`, model `llama31`)

## 1. 通常の質問 (`/ask`)

```mermaid
sequenceDiagram
    autonumber
    actor User
    participant UI as Chat UI<br/>(page.js)
    participant API as Next.js API<br/>/api/chat
    participant Coco as coco_execs<br/>FastAPI :8616 /ask
    participant KB as knowledge/<br/>learned/*.yaml
    participant LLM as LocalAI :8823<br/>/v1/chat/completions
    participant Tool as Tools<br/>(web_search, Miranda, Kyoko, ...)

    User->>UI: メッセージ入力・送信
    UI->>UI: "Thinking..." を表示
    UI->>API: POST /api/chat {query}
    API->>API: query 必須チェック (空なら 400)
    API->>Coco: POST /ask {query}

    alt /store: コマンド
        Coco->>KB: memory.md の先頭に追記
        Coco-->>API: {answer}
    else スキル一致 (/learn など)
        Coco->>Coco: run_skill() (handler または prompt skill)
        Coco-->>API: {answer}
    else メディアURL表示依頼
        Coco->>Coco: try_handle_media_display_request()
        Coco-->>API: {tool: "media_preview", answer}
    else 通常の質問
        Coco->>KB: retrieve_knowledge(query)
        KB-->>Coco: 関連ナレッジ
        Coco->>Coco: rag_messages() で system + knowledge + user を組み立て
        Coco->>LLM: call_llm(messages, tools=LLM_TOOL_LIST)
        opt context size エラー
            Coco->>LLM: _retry_llm_with_compacted_payload()
        end
        LLM-->>Coco: choices[0].message
        Coco->>Coco: extract_assistant_message()

        alt tool_calls なし
            Coco->>Coco: maybe_rewrite_media_refusal()
            Coco-->>API: {answer}
        else tool_calls あり (ReAct ループ: web_search / Miranda / Kyoko / Canva)
            loop max_steps まで
                Coco->>Tool: execute_tool(name, args)
                Tool-->>Coco: result
                Coco->>LLM: call_llm(conversation + tool結果, tools)<br/>(最終ステップは tools なし)
                LLM-->>Coco: message
                Note over Coco: tool_calls が無くなれば終了
            end
            Coco-->>API: {tool, tool_result, tool_results, answer}
        else generate_image
            Coco->>Coco: start_image_job() (バックグラウンド)
            Coco-->>API: {tool, tool_result: job, answer: "生成中"}
        else その他の単発ツール
            Coco->>Tool: execute_tool(name, args)
            Tool-->>Coco: result
            Coco->>LLM: call_llm(messages + tool結果)
            LLM-->>Coco: 最終回答
            Coco-->>API: {tool, tool_result, answer}
        end
    end

    API->>API: ensureImageExists() / buildImageUrl()
    API-->>UI: {...data, imageUrl}
    UI-->>User: 回答を表示 (画像・確認パネル含む)

    opt 画像ジョブ実行中
        loop 完了までポーリング
            UI->>API: GET /api/image-job?id=...
            API->>Coco: GET /image_jobs/{job_id}
            Coco-->>UI: status / image
        end
    end
```

## 2. DAZ シーン変更 (確認フロー `/confirm`)

`modify_daz_scene` は実行前にユーザー確認を挟み、承認後に ReAct ループを再開する。

```mermaid
sequenceDiagram
    autonumber
    actor User
    participant UI as Chat UI
    participant API as Next.js API<br/>/api/chat, /api/confirm
    participant Coco as coco_execs<br/>/ask, /confirm
    participant LLM as LocalAI
    participant DAZ as DAZ Studio

    UI->>API: POST /api/chat {query}
    API->>Coco: POST /ask
    Coco->>LLM: call_llm(messages, tools)
    LLM-->>Coco: tool_calls: DAZ ツール
    loop run_daz_react
        alt 参照系ツール
            Coco->>DAZ: execute_tool()
            DAZ-->>Coco: result
            Coco->>LLM: call_llm(conversation, DAZ_TOOL_LIST)
            LLM-->>Coco: message
        else modify_daz_scene
            Coco->>Coco: pending_daz_changes.add(script, conversation)
            Coco-->>API: {answer, confirmation: {id, summary, script}}
        end
    end
    API-->>UI: 確認パネル表示
    User->>UI: 承認 / キャンセル
    UI->>API: POST /api/confirm {id, approved}
    API->>Coco: POST /confirm
    alt 承認
        Coco->>DAZ: apply_daz_change(script)
        DAZ-->>Coco: result
        Coco->>LLM: call_llm(conversation + result, DAZ_TOOL_LIST)
        LLM-->>Coco: message
        Coco->>Coco: run_daz_react() を再開
        Coco-->>API: {tool, tool_result, answer}
    else キャンセル / 期限切れ
        Coco-->>API: {answer: "キャンセルしました"}
    end
    API-->>UI: 結果表示
```

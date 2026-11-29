import os
import sys
import requests
import json

LOCALAI_URL = os.environ.get(
    "LOCALAI_URL", "http://localhost:8823/v1/chat/completions"
)
FASTAPI_URL = "http://192.168.10.8:1564/sql"
MODEL = "llama31"


def call_llm(messages, tools=None):
    payload = {
        "model": MODEL,
        "messages": messages,
    }

    if tools:
        payload["tools"] = tools

    res = requests.post(LOCALAI_URL, json=payload)
    return res.json()


def call_mysql(query: str):
    res = requests.get(
        FASTAPI_URL,
        params={"query": query}
    )
    return res.json()


def main():
    user_input = " ".join(sys.argv[1:])

    tools = [
        {
            "type": "function",
            "function": {
                "name": "query_mysql",
                "description": "Execute SQL query",
                "parameters": {
                    "type": "object",
                    "properties": {
                        "query": {"type": "string"}
                    },
                    "required": ["query"]
                }
            }
        }
    ]

    # =========================
    # ① LLM: SQL生成
    # =========================
    res1 = call_llm([
        {"role": "user", "content": user_input}
    ], tools=tools)

    msg = res1["choices"][0]["message"]

    tool_call = msg["tool_calls"][0]
    args = json.loads(tool_call["function"]["arguments"])

    sql = args["query"]

    # =========================
    # ② Tool実行（MySQL）
    # =========================
    db_result = call_mysql(sql)

    print("DB RESULT:", db_result)

    # =========================
    # ③ LLMに結果を戻す（重要）
    # =========================
    res2 = call_llm([
        {"role": "user", "content": user_input},

        {"role": "assistant", "content": "", "tool_calls": [tool_call]},

        {
            "role": "tool",
            "tool_call_id": tool_call["id"],
            "content": json.dumps(db_result)
        }
    ])

    final_answer = res2["choices"][0]["message"]["content"]

    print("\nFINAL ANSWER:")
    print(final_answer)


if __name__ == "__main__":
    main()

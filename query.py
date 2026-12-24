import os
import sys
import time

import load_env  # noqa: F401
from google import genai
from google.genai import errors, types

STORE_DISPLAY_NAME = "OptiSigns-KB"
MODEL_NAME = os.getenv("GEMINI_MODEL", "gemini-3.5-flash-lite")
MAX_RETRIES = 3

SYSTEM_INSTRUCTION = """You are OptiBot, the customer-support bot for OptiSigns.com.
• Tone: helpful, factual, concise.
• Only answer using the uploaded docs.
• Max 5 bullet points; else link to the doc.
• Cite up to 3 "Article URL:" lines per reply."""


def get_store_name(client: genai.Client) -> str:
    env_store = os.getenv("FILE_SEARCH_STORE_NAME", "").strip()
    if env_store:
        return env_store

    for store in client.file_search_stores.list():
        if store.display_name == STORE_DISPLAY_NAME:
            return store.name

    raise RuntimeError(
        f"Không tìm thấy File Search Store '{STORE_DISPLAY_NAME}'. "
        "Hãy chạy upload_gemini_store.py trước hoặc đặt FILE_SEARCH_STORE_NAME trong .env."
    )


def ask(client: genai.Client, store_name: str, question: str) -> str:
    config = types.GenerateContentConfig(
        system_instruction=SYSTEM_INSTRUCTION,
        tools=[
            types.Tool(
                file_search=types.FileSearch(
                    file_search_store_names=[store_name]
                )
            )
        ],
    )
    for attempt in range(1, MAX_RETRIES + 1):
        try:
            response = client.models.generate_content(
                model=MODEL_NAME,
                contents=question,
                config=config,
            )
            return response.text or ""
        except errors.ServerError as exc:
            if exc.code == 503 and attempt < MAX_RETRIES:
                wait = 2**attempt
                print(f"[WARN] Model đang quá tải (503). Thử lại sau {wait}s ({attempt}/{MAX_RETRIES})...")
                time.sleep(wait)
                continue
            raise
    return ""


def main():
    client = genai.Client()
    store_name = get_store_name(client)
    print(f"[INFO] Using store: {store_name} | model: {MODEL_NAME}")

    if len(sys.argv) > 1:
        question = " ".join(sys.argv[1:]).strip()
        if question:
            print(ask(client, store_name, question))
        return

    print("Nhập câu hỏi (gõ 'exit' hoặc 'quit' để thoát):")
    while True:
        try:
            question = input("\nYou: ").strip()
        except (EOFError, KeyboardInterrupt):
            print()
            break
        if not question:
            continue
        if question.lower() in {"exit", "quit"}:
            break
        answer = ask(client, store_name, question)
        print(f"\nOptiBot:\n{answer}")


if __name__ == "__main__":
    main()

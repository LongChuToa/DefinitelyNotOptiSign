from collections import defaultdict
import glob
import math
import os
import time

import load_env  # noqa: F401
from google import genai
from google.genai import errors, types

MD_DIR = "output_md"
STORE_DISPLAY_NAME = "OptiSigns-KB"
MAX_WORDS_PER_CHUNK = int(os.getenv("MAX_TOKENS_PER_CHUNK", "400"))
MAX_OVERLAP_WORDS = int(os.getenv("MAX_OVERLAP_TOKENS", "80"))
MAX_API_RETRIES = 3


def estimate_chunks_whitespace(text: str, max_words: int, overlap: int) -> int:
    words = len(text.split())
    if words <= max_words:
        return 1
    step = max_words - overlap
    return 1 + math.ceil((words - max_words) / step)


def _call_with_retry(fn, *args, **kwargs):
    for attempt in range(1, MAX_API_RETRIES + 1):
        try:
            return fn(*args, **kwargs)
        except errors.ServerError as exc:
            if attempt < MAX_API_RETRIES:
                wait = 2**attempt
                print(
                    f"[WARN] Gemini ServerError ({exc.code}). "
                    f"Retrying in {wait}s ({attempt}/{MAX_API_RETRIES})..."
                )
                time.sleep(wait)
                continue
            raise
        except errors.ClientError as exc:
            if exc.code == 429 and attempt < MAX_API_RETRIES:
                wait = 2**attempt
                print(
                    f"[WARN] Gemini Rate Limit (429). "
                    f"Retrying in {wait}s ({attempt}/{MAX_API_RETRIES})..."
                )
                time.sleep(wait)
                continue
            raise


def get_or_create_store(
    client: genai.Client, display_name: str = STORE_DISPLAY_NAME
) -> str:
    """Lấy File Search Store hiện có (theo env hoặc display_name), chưa có thì tạo mới."""
    env_store = os.getenv("FILE_SEARCH_STORE_NAME", "").strip()
    if env_store:
        return env_store

    for store in _call_with_retry(client.file_search_stores.list):
        if store.display_name == display_name:
            return store.name

    store = _call_with_retry(
        client.file_search_stores.create,
        config={"display_name": display_name},
    )
    print(f"[INFO] Created File Search Store: {store.name}")
    return store.name


def extract_doc_metadata(doc) -> dict[str, str]:
    """Đọc custom_metadata của một Document thành dict {key: value}."""
    meta: dict[str, str] = {}
    for item in getattr(doc, "custom_metadata", None) or []:
        key = getattr(item, "key", None)
        if not key:
            continue
        if getattr(item, "string_value", None) is not None:
            meta[key] = item.string_value
        elif getattr(item, "numeric_value", None) is not None:
            meta[key] = str(item.numeric_value)
    return meta


def list_store_documents(
    client: genai.Client, store_name: str
) -> tuple[dict[str, list], dict[str, list], int]:
    """Lấy toàn bộ Document trên Store, lập chỉ mục theo article_id và display_name."""
    by_article_id: dict[str, list] = defaultdict(list)
    by_display_name: dict[str, list] = defaultdict(list)
    total = 0

    pager = _call_with_retry(
        client.file_search_stores.documents.list, parent=store_name
    )
    for doc in pager:
        total += 1
        meta = extract_doc_metadata(doc)
        article_id = meta.get("article_id")
        if article_id:
            by_article_id[article_id].append(doc)
        if getattr(doc, "display_name", None):
            by_display_name[doc.display_name].append(doc)

    return dict(by_article_id), dict(by_display_name), total


def delete_store_document(client: genai.Client, doc_name: str) -> None:
    """Xóa một Document khỏi File Search Store (kèm toàn bộ chunks)."""
    try:
        _call_with_retry(
            client.file_search_stores.documents.delete,
            name=doc_name,
            config=types.DeleteDocumentConfig(force=True),
        )
    except errors.ClientError as exc:
        if exc.code == 404:
            return
        raise


def upload_article_document(
    client: genai.Client,
    store_name: str,
    filepath: str,
    display_name: str | None = None,
    article_id: str | None = None,
    sha256: str | None = None,
    updated_at: str | None = None,
) -> None:
    """Upload file Markdown vào File Search Store kèm chunking_config & custom_metadata."""
    resolved_display_name = display_name or os.path.basename(filepath)
    custom_metadata = []
    if article_id:
        custom_metadata.append(
            types.CustomMetadata(key="article_id", string_value=str(article_id))
        )
    if sha256:
        custom_metadata.append(
            types.CustomMetadata(key="sha256", string_value=sha256)
        )
    if updated_at:
        custom_metadata.append(
            types.CustomMetadata(key="updated_at", string_value=str(updated_at))
        )

    upload_cfg = types.UploadToFileSearchStoreConfig(
        display_name=resolved_display_name,
        custom_metadata=custom_metadata or None,
        chunking_config=types.ChunkingConfig(
            white_space_config=types.WhiteSpaceConfig(
                max_tokens_per_chunk=MAX_WORDS_PER_CHUNK,
                max_overlap_tokens=MAX_OVERLAP_WORDS,
            )
        ),
    )

    op = _call_with_retry(
        client.file_search_stores.upload_to_file_search_store,
        file=filepath,
        file_search_store_name=store_name,
        config=upload_cfg,
    )
    while not op.done:
        time.sleep(1)
        op = _call_with_retry(client.operations.get, op)

    if getattr(op, "error", None):
        raise RuntimeError(
            f"Upload operation failed for '{resolved_display_name}': {op.error}"
        )


def main():
    client = genai.Client()
    md_files = sorted(glob.glob(os.path.join(MD_DIR, "*.md")))
    if not md_files:
        raise RuntimeError(f"Không tìm thấy file .md nào trong '{MD_DIR}'")

    store_name = get_or_create_store(client, STORE_DISPLAY_NAME)
    print(f"[INFO] Using File Search Store: {store_name}")

    uploaded_count = 0
    total_chunks = 0

    for path in md_files:
        with open(path, "r", encoding="utf-8") as f:
            text = f.read()
        chunks = estimate_chunks_whitespace(
            text, MAX_WORDS_PER_CHUNK, MAX_OVERLAP_WORDS
        )
        upload_article_document(
            client=client,
            store_name=store_name,
            filepath=path,
            display_name=os.path.basename(path),
        )
        uploaded_count += 1
        total_chunks += chunks
        print(f"  - Indexed {os.path.basename(path)} (~{chunks} chunks)")

    print("\n=== EMBEDDING SUMMARY ===")
    print(f"Store Name      : {store_name}")
    print(f"Files Embedded  : {uploaded_count}/{len(md_files)}")
    print(
        f"Estimated Chunks: {total_chunks} "
        f"(white_space max={MAX_WORDS_PER_CHUNK}, overlap={MAX_OVERLAP_WORDS})"
    )


if __name__ == "__main__":
    main()

from datetime import datetime, timezone
import hashlib
import json
import os
from pathlib import Path
import sys
import time

import load_env  # noqa: F401
from google import genai
import requests

from scrape_optisigns import (
    MIN_ARTICLES,
    OUTPUT_DIR,
    fetch_articles,
    render_article_markdown,
)
from upload_gemini_store import (
    STORE_DISPLAY_NAME,
    delete_store_document,
    extract_doc_metadata,
    get_or_create_store,
    list_store_documents,
    upload_article_document,
)

ARTIFACT_PATH = Path(os.getenv("ARTIFACT_PATH", "artifacts/last_run.json"))


def compute_sha256(text: str) -> str:
    return hashlib.sha256(text.encode("utf-8")).hexdigest()


def find_matching_docs(
    article_id: str,
    filename: str,
    docs_by_id: dict[str, list],
    docs_by_name: dict[str, list],
) -> list:
    """Gộp các Document khớp theo article_id hoặc display_name (tránh trùng theo doc.name)."""
    seen_names: set[str] = set()
    matched = []
    for doc in docs_by_id.get(article_id, []) + docs_by_name.get(filename, []):
        doc_name = getattr(doc, "name", None)
        if doc_name and doc_name not in seen_names:
            seen_names.add(doc_name)
            matched.append(doc)
    return matched


def classify_delta(matched_docs: list, new_sha256: str) -> tuple[str, str]:
    """Phân loại hành động: ('add' | 'update' | 'skip', old_sha256_or_reason)."""
    if not matched_docs:
        return "add", "new"

    if len(matched_docs) == 1:
        meta = extract_doc_metadata(matched_docs[0])
        old_sha = meta.get("sha256", "")
        if old_sha == new_sha256:
            return "skip", old_sha
        return "update", old_sha or "no-metadata"

    # Có nhiều bản trùng nhau trên Store -> upload bản chuẩn và dọn các bản cũ
    first_sha = extract_doc_metadata(matched_docs[0]).get("sha256", "")
    return "update", f"duplicate({len(matched_docs)}):{first_sha or 'no-metadata'}"


def publish_report_to_gist(report: dict) -> str | None:
    """Tùy chọn: Đẩy last_run.json lên Public GitHub Gist nếu có GIST_TOKEN & GIST_ID."""
    gist_token = os.getenv("GIST_TOKEN", "").strip()
    gist_id = os.getenv("GIST_ID", "").strip()
    if not (gist_token and gist_id):
        return None

    url = f"https://api.github.com/gists/{gist_id}"
    payload = {
        "description": (
            f"OptiSigns Daily Scraper Sync - {report['run_timestamp_utc']} "
            f"(added={report['counts']['added']}, "
            f"updated={report['counts']['updated']}, "
            f"skipped={report['counts']['skipped']})"
        ),
        "files": {
            "last_run.json": {
                "content": json.dumps(report, indent=2, ensure_ascii=False)
            }
        },
    }
    resp = requests.patch(
        url,
        headers={
            "Authorization": f"Bearer {gist_token}",
            "Accept": "application/vnd.github+json",
        },
        json=payload,
        timeout=20,
    )
    resp.raise_for_status()
    html_url = resp.json().get("html_url") or f"https://gist.github.com/{gist_id}"
    print(f"[INFO] Published public artefact to Gist: {html_url}")
    return html_url


def run_daily_sync(
    client: genai.Client | None = None,
    limit: int = MIN_ARTICLES,
    output_dir: str = OUTPUT_DIR,
    artifact_path: Path = ARTIFACT_PATH,
) -> dict:
    start_ts = time.time()
    run_ts = datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
    print(f"[INFO] Starting OptiSigns daily sync job at {run_ts}...")

    client = client or genai.Client()
    store_name = get_or_create_store(client, STORE_DISPLAY_NAME)
    print(f"[INFO] Target File Search Store: {store_name}")

    docs_by_id, docs_by_name, existing_total = list_store_documents(
        client, store_name
    )
    print(f"[INFO] Found {existing_total} existing document(s) in store.")

    articles = fetch_articles(limit=limit)
    print(f"[INFO] Scraped {len(articles)} article(s) from OptiSigns Help Center.")
    if not articles:
        raise RuntimeError("No articles returned from OptiSigns Help Center API.")

    os.makedirs(output_dir, exist_ok=True)

    added_articles: list[str] = []
    updated_articles: list[str] = []
    skipped_articles: list[str] = []
    failed_articles: list[dict[str, str]] = []

    for art in articles:
        article_id = str(art["id"])
        updated_at = str(art.get("updated_at") or "")
        filename, content = render_article_markdown(art)
        new_sha256 = compute_sha256(content)

        filepath = os.path.join(output_dir, filename)
        with open(filepath, "w", encoding="utf-8") as f:
            f.write(content)

        matched_docs = find_matching_docs(
            article_id=article_id,
            filename=filename,
            docs_by_id=docs_by_id,
            docs_by_name=docs_by_name,
        )
        action, old_info = classify_delta(matched_docs, new_sha256)

        try:
            if action == "skip":
                skipped_articles.append(filename)
                print(f"[SKIP]   {filename} (sha256={new_sha256[:12]})")
            elif action == "add":
                upload_article_document(
                    client=client,
                    store_name=store_name,
                    filepath=filepath,
                    display_name=filename,
                    article_id=article_id,
                    sha256=new_sha256,
                    updated_at=updated_at,
                )
                added_articles.append(filename)
                print(f"[ADD]    {filename} (id={article_id}, sha256={new_sha256[:12]})")
            elif action == "update":
                # Upload phiên bản mới trước rồi mới xóa bản cũ để tránh mất dữ liệu nếu lỗi mạng
                upload_article_document(
                    client=client,
                    store_name=store_name,
                    filepath=filepath,
                    display_name=filename,
                    article_id=article_id,
                    sha256=new_sha256,
                    updated_at=updated_at,
                )
                for old_doc in matched_docs:
                    delete_store_document(client, old_doc.name)
                updated_articles.append(filename)
                print(
                    f"[UPDATE] {filename} "
                    f"(old={old_info[:16]} -> new={new_sha256[:12]})"
                )
        except Exception as exc:
            failed_articles.append({"file": filename, "error": str(exc)})
            print(f"[ERROR]  Failed to process {filename}: {exc}")

    duration_seconds = round(time.time() - start_ts, 2)
    report = {
        "run_timestamp_utc": run_ts,
        "duration_seconds": duration_seconds,
        "store_name": store_name,
        "total_scraped": len(articles),
        "existing_store_documents_before_sync": existing_total,
        "counts": {
            "added": len(added_articles),
            "updated": len(updated_articles),
            "skipped": len(skipped_articles),
            "failed": len(failed_articles),
        },
        "added_articles": added_articles,
        "updated_articles": updated_articles,
        "skipped_articles": skipped_articles,
        "failed_articles": failed_articles,
    }

    artifact_path.parent.mkdir(parents=True, exist_ok=True)
    artifact_path.write_text(
        json.dumps(report, indent=2, ensure_ascii=False), encoding="utf-8"
    )

    try:
        gist_url = publish_report_to_gist(report)
        if gist_url:
            report["public_artefact_url"] = gist_url
            artifact_path.write_text(
                json.dumps(report, indent=2, ensure_ascii=False),
                encoding="utf-8",
            )
    except Exception as exc:
        print(f"[WARN] Failed to publish report to Gist: {exc}")

    print("\n=== DAILY SCRAPER-UPLOADER SUMMARY ===")
    print(f"Run Timestamp (UTC): {run_ts}")
    print(f"Store Name         : {store_name}")
    print(f"Total Scraped      : {len(articles)}")
    print(f"Added              : {report['counts']['added']}")
    print(f"Updated            : {report['counts']['updated']}")
    print(f"Skipped            : {report['counts']['skipped']}")
    print(f"Failed             : {report['counts']['failed']}")
    print(f"Duration           : {duration_seconds}s")
    print(f"Artefact Saved     : {artifact_path}")

    return report


def main() -> None:
    report = run_daily_sync()
    if report["counts"]["failed"] > 0:
        sys.exit(1)


if __name__ == "__main__":
    main()

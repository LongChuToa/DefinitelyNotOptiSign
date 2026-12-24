import os
import re
import time
from urllib.parse import urlparse

import load_env  # noqa: F401
import requests
from bs4 import BeautifulSoup
from markdownify import MarkdownConverter

API_URL = "https://support.optisigns.com/api/v2/help_center/en-us/articles.json"
OUTPUT_DIR = "output_md"
MIN_ARTICLES = int(os.getenv("MIN_ARTICLES", "35"))
MAX_HTTP_RETRIES = 3


class CleanMarkdownConverter(MarkdownConverter):
    """Tùy biến nhỏ để giữ code block có ngôn ngữ (nếu có class language-xxx)."""

    def convert_pre(self, el, text, parent_tags=None):
        code_el = el.find("code")
        lang = ""
        if code_el and code_el.get("class"):
            for cls in code_el.get("class"):
                if cls.startswith("language-"):
                    lang = cls.replace("language-", "").strip()
                    break
        code_text = code_el.get_text() if code_el else el.get_text()
        code_text = code_text.strip("\n")
        return f"\n\n```{lang}\n{code_text}\n```\n\n"


def html_to_clean_markdown(html: str) -> str:
    soup = BeautifulSoup(html, "html.parser")

    # 1. Loại bỏ các thẻ rác / nav / ads nếu xuất hiện trong body
    for tag in soup(["script", "style", "nav", "footer", "aside", "noscript"]):
        tag.decompose()

    # 2. Chuyển sang Markdown (giữ nguyên relative links trong href, heading ATX)
    converter = CleanMarkdownConverter(heading_style="ATX", bullets="-")
    md = converter.convert_soup(soup)

    # 3. Chuẩn hóa khoảng trắng và dòng trống
    md = re.sub(r"[ \t]+\n", "\n", md)
    md = re.sub(r"\n{3,}", "\n\n", md)
    return md.strip()


def make_slug(article: dict) -> str:
    html_url = article.get("html_url", "")
    path = urlparse(html_url).path.rstrip("/")
    if "/articles/" in path:
        raw_slug = path.split("/articles/")[-1]
        slug = re.sub(r"[^a-zA-Z0-9-]+", "-", raw_slug).strip("-").lower()
        if slug:
            return slug

    # Fallback: tạo slug từ title + id
    title = article.get("title", "article").lower()
    slug = re.sub(r"[^a-z0-9]+", "-", title).strip("-")
    return f"{article['id']}-{slug}"


def render_article_markdown(article: dict) -> tuple[str, str]:
    """Trả về (filename, markdown_content) đã chuẩn hóa cho một bài viết."""
    slug = make_slug(article)
    title = (article.get("title") or "").strip()
    html_url = article.get("html_url", "")
    updated_at = article.get("updated_at", "")
    md_body = html_to_clean_markdown(article["body"])
    escaped_title = title.replace('"', '\\"')

    content = (
        f"---\n"
        f"id: {article['id']}\n"
        f'title: "{escaped_title}"\n'
        f"url: {html_url}\n"
        f"updated_at: {updated_at}\n"
        f"---\n\n"
        f"# {title}\n\n"
        f"Article URL: {html_url}\n\n"
        f"{md_body}\n"
    )
    return f"{slug}.md", content


def _get_with_retry(url: str, headers: dict) -> requests.Response:
    for attempt in range(1, MAX_HTTP_RETRIES + 1):
        try:
            resp = requests.get(url, headers=headers, timeout=20)
            if resp.status_code == 429:
                retry_after = int(resp.headers.get("Retry-After", 5))
                time.sleep(retry_after)
                continue
            if resp.status_code in {500, 502, 503, 504} and attempt < MAX_HTTP_RETRIES:
                time.sleep(2**attempt)
                continue
            resp.raise_for_status()
            return resp
        except requests.RequestException:
            if attempt >= MAX_HTTP_RETRIES:
                raise
            time.sleep(2**attempt)
    raise RuntimeError(f"Failed to fetch {url} after {MAX_HTTP_RETRIES} retries")


def fetch_articles(limit: int = MIN_ARTICLES) -> list[dict]:
    articles = []
    url = f"{API_URL}?per_page=50"
    headers = {"User-Agent": "OptiSigns-KB-Scraper/1.0"}

    while url and len(articles) < limit:
        resp = _get_with_retry(url, headers=headers)
        data = resp.json()

        for item in data.get("articles", []):
            if item.get("draft") or not (item.get("body") or "").strip():
                continue
            articles.append(item)
            if len(articles) >= limit:
                break

        url = data.get("next_page")

    return articles


def main():
    os.makedirs(OUTPUT_DIR, exist_ok=True)
    articles = fetch_articles(limit=MIN_ARTICLES)

    for art in articles:
        filename, content = render_article_markdown(art)
        filepath = os.path.join(OUTPUT_DIR, filename)
        with open(filepath, "w", encoding="utf-8") as f:
            f.write(content)

    print(f"Đã lưu thành công {len(articles)} bài viết vào thư mục '{OUTPUT_DIR}/'")


if __name__ == "__main__":
    main()

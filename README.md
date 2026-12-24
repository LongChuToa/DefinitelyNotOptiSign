# OptiBot — OptiSigns Help Center RAG & Daily Scraper Job

End-to-end Retrieval-Augmented Generation (RAG) pipeline and scheduled daily sync job for the **OptiSigns Help Center**:

1. **Scraper (`scrape_optisigns.py`)** — Fetches Help Center articles via the Zendesk API, strips navigation/boilerplate HTML, and converts content into clean Markdown with metadata and `Article URL:` headers.
2. **Delta Sync & Uploader (`main.py`, `upload_gemini_store.py`)** — Computes `SHA-256` hashes of normalized Markdown and compares them against `custom_metadata` stored directly on documents inside a **Google Gemini File Search Store** (`OptiSigns-KB`). Only new or modified articles are uploaded; unchanged articles are skipped.
3. **Support Assistant (`query.py`)** — CLI assistant (**OptiBot**) grounded strictly on the uploaded File Search Store documents, citing up to 3 `Article URL:` links per response.
4. **Daily Cloud Job (`Dockerfile`, `.github/workflows/daily_scraper.yml`)** — Containerized job scheduled to run once per day (`0 2 * * *` UTC), logging `added`, `updated`, and `skipped` counts and exporting `artifacts/last_run.json`.

---

## Project Structure

```text
.
├── main.py                  # Daily job entrypoint (re-scrape -> detect delta -> upload delta -> log & artefact)
├── scrape_optisigns.py      # Zendesk Help Center scraper & HTML-to-Markdown converter
├── upload_gemini_store.py   # Gemini File Search Store helpers & initial uploader
├── query.py                 # OptiBot CLI (single-question & interactive chat modes)
├── load_env.py              # Automatic .env loader imported by all scripts
├── requirements.txt         # Python dependencies
├── Dockerfile               # Production container image for daily scheduled runs
├── .env.example             # Environment variable template
└── .github/workflows/
    └── daily_scraper.yml    # Daily scheduled Docker job (02:00 UTC) + artefact upload
```

---

## Setup

### Prerequisites
- **Python 3.11+** (and/or **Docker**)
- A **Google Gemini API Key** ([Google AI Studio](https://aistudio.google.com/apikey))

### 1. Install Dependencies

```bash
# Clone the repository
git clone <YOUR_REPO_URL>
cd NotOptiSign

# (Optional) Create and activate a virtual environment
python -m venv .venv
# Windows (PowerShell):
.venv\Scripts\Activate.ps1
# macOS / Linux:
source .venv/bin/activate

# Install required packages
pip install -r requirements.txt
```

### 2. Configure Environment Variables

Copy `.env.example` to `.env` and fill in your credentials:

```bash
cp .env.example .env
```

| Variable | Required | Default | Description |
| :--- | :---: | :--- | :--- |
| `GEMINI_API_KEY` | **Yes** | — | Google Gemini API key used for File Search Store & generation |
| `FILE_SEARCH_STORE_NAME` | No | Auto-resolved | Pin a specific store ID (e.g. `fileSearchStores/xxxxxxxxxxxxxxxxxxxxx`) |
| `GEMINI_MODEL` | No | `gemini-3.5-flash-lite` | Gemini model used by `query.py` |
| `MIN_ARTICLES` | No | `35` | Number of Help Center articles to scrape per sync |
| `GIST_TOKEN` | No | — | GitHub token (with `gist` scope) to auto-publish `last_run.json` |
| `GIST_ID` | No | — | Public GitHub Gist ID for hosting the latest run artefact |

---

## How to Run Locally

### 1. Run the Scraper & Delta Uploader (`main.py`)

Runs a full sync cycle: scrapes the latest articles, detects new/updated articles via `SHA-256`, uploads only the delta to Gemini File Search Store, logs counts, and writes `artifacts/last_run.json`:

```bash
python main.py
```

Example output on a subsequent run with no upstream article changes:

```text
=== DAILY SCRAPER-UPLOADER SUMMARY ===
Run Timestamp (UTC): 2026-12-24T03:21:32Z
Store Name         : fileSearchStores/xxxxxxxxxxxxxxxxxxxxx
Total Scraped      : 35
Added              : 0
Updated            : 0
Skipped            : 35
Failed             : 0
Duration           : 5.1s
Artefact Saved     : artifacts/last_run.json
```

### 2. Ask OptiBot Questions (`query.py`)

**Single question via CLI argument:**

```bash
python query.py "How do I use Trash to restore deleted content?"
```

**Interactive chat mode** (type `exit` or `quit` to leave):

```bash
python query.py
```

### 3. Run via Docker

Build the container image:

```bash
docker build -t optisigns-daily-job .
```

Run the daily sync container locally:

```powershell
# Windows PowerShell
docker run --rm --env-file .env -v "${PWD}/artifacts:/app/artifacts" optisigns-daily-job
```

```bash
# Linux / macOS
docker run --rm --env-file .env -v "$(pwd)/artifacts:/app/artifacts" optisigns-daily-job
```

---

## Chunking Strategy

- **Strategy:** Static token-based chunking (`max_chunk_size_tokens=600`, `chunk_overlap_tokens=150`).
- **Why:**
  - Help Center articles typically consist of short step-by-step troubleshooting guides and setup instructions. A 600-token chunk is large enough to keep a full section (heading + steps + code snippet) intact without diluting semantic search precision.
  - A 150-token overlap (25%) prevents context loss across section boundaries (e.g., when a heading and its steps split across two chunks).
  - Keeping chunks moderate in size also helps stay within retrieval context limits while allowing the assistant to cite up to 3 distinct articles per reply.

---

## Link to Daily Job Logs & Last Run Artefact

- **Schedule:** Runs once per day at `02:00 UTC` (`0 2 * * *`).
- **Stateless Delta Mechanism:** Each uploaded document in the Gemini File Search Store carries `custom_metadata` (`article_id`, `sha256`, `updated_at`). Because state lives directly in the File Search Store, ephemeral cloud containers detect `added`, `updated`, and `skipped` articles accurately across daily runs without requiring persistent local disk.
- **Daily Job Logs:** [View Scheduled Job Run Logs](https://github.com/LongChuToa/DefinitelyNotOptiSign/actions)
- **Last Run Artefact (`last_run.json`):** [View Last Run Artefact](https://github.com/LongChuToa/DefinitelyNotOptiSign/actions/runs/51504222283)

---

## Screenshot of Assistant Answering a Sample Question

**Sample Question:**
> *"How do I add a YouTube video??"*

![OptiBot answering a sample question](docs/optibot_screenshot.png)

# College FAQ Chatbot (Telegram + Web Admin + Multilingual Embeddings)

A 24/7 College FAQ Chatbot that answers student questions strictly from **official college documents** using multilingual sentence embeddings (`English`, `Telugu / తెలుగు`, and mixed `Tenglish`).

## How It Solves Every Limitation

| # | Limitation | How This Project Solves It |
|---|---|---|
| 01 | **Hallucinations / wrong answers** | No free-form LLM generation. Returns **only** verified official FAQ entries when cosine similarity ≥ `SIMILARITY_THRESHOLD` (default `0.48`). Otherwise replies verbatim: **`Please contact the office.`** |
| 02 | **Outdated information** | Staff can update FAQs anytime via the **Staff Web Admin Panel** (`/admin`), bulk **CSV import/export**, or `data/faqs.json`. The running Telegram bot auto-detects file changes (SHA-256 fingerprint) and rebuilds embeddings automatically. |
| 03 | **Different phrasings & Telugu/English mix** | Uses `sentence-transformers/paraphrase-multilingual-MiniLM-L12-v2` with **multi-vector matching** across every FAQ's canonical question plus English, Tenglish (`fee last date eppudu`), and Telugu script (`హాస్టల్ మెస్ టైమింగ్స్ ఏంటి`) alternate phrasings. |
| 04 | **Privacy** | `privacy.py` blocks and warns whenever a message looks like an Aadhaar number, PAN, phone number, email, bank account number, password, OTP, or PIN. Never stores Telegram user IDs, names, or usernames in feedback or unanswered-query logs. |
| Bonus | **50 FAQs, Telegram & Feedback loop** | Includes **50 ready-to-customize official FAQs** (`data/faqs.json`), a **Telegram Bot** (`bot.py`), inline **"Was this helpful?"** 👍/👎 buttons, and a **Staff Admin Dashboard** flagging low-rated FAQs and PII-scrubbed unanswered queries. |

---

## Project Structure

```text
college_FAQ_chatbot/
├── data/
│   ├── faqs.json              # 50 common official college FAQs (English + Tenglish + Telugu)
│   └── faqs_template.csv      # Example CSV format for bulk updates
├── templates/
│   ├── chat.html              # Student web chat demo (served at /)
│   ├── admin_login.html       # Staff login page (/admin/login)
│   └── admin.html             # Staff FAQ management & feedback dashboard (/admin)
├── config.py                  # Loads .env settings and defaults
├── privacy.py                 # PII detector & sanitizer (no personal data logged)
├── faq_store.py               # Atomic JSON storage, CSV import/export, anonymous feedback
├── semantic_engine.py         # Multilingual sentence-embedding index + disk cache
├── bot.py                     # Telegram bot with category browser & 👍/👎 feedback buttons
├── admin_app.py               # Flask Student Chat demo + Staff Admin Panel
├── cli_test.py                # Local terminal tester (interactive & --batch)
├── requirements.txt
└── .env.example
```

---

## Quick Setup (Windows)

### One-Click Launchers (Recommended)
- Double-click [setup.bat](file:///c:/Users/gedel/OneDrive/Desktop/college_FAQ_chatbot/setup.bat) to create `.venv`, create `.env`, install dependencies, and pre-cache embeddings.
- Double-click [start_web.bat](file:///c:/Users/gedel/OneDrive/Desktop/college_FAQ_chatbot/start_web.bat) to launch the Student Web Chat (`http://127.0.0.1:5050/`) and Staff Admin Panel (`http://127.0.0.1:5050/admin`) and open your browser automatically.
- Double-click [start_bot.bat](file:///c:/Users/gedel/OneDrive/Desktop/college_FAQ_chatbot/start_bot.bat) to launch the Telegram bot (if `TELEGRAM_BOT_TOKEN` isn't set yet, it opens `.env` in Notepad for you).

### Manual Setup (PowerShell)

### 1. Create a virtual environment and install dependencies

```powershell
python -m venv .venv
.\.venv\Scripts\Activate.ps1
pip install -r requirements.txt
```

### 2. Configure `.env`

```powershell
Copy-Item .env.example .env
```

Edit `.env` and set:
- `TELEGRAM_BOT_TOKEN` — get this from **@BotFather** on Telegram (`/newbot`)
- `STAFF_ADMIN_PASSWORD` — strong password for `/admin`
- `FLASK_SECRET_KEY` — any long random string
- `STAFF_TELEGRAM_IDS` *(optional)* — comma-separated numeric Telegram IDs allowed to run `/reload`

> **Before going live:** Review and update the placeholder office locations, timings, fees, and notice references in `data/faqs.json` so they match your college's official circulars.

---

## Running & Testing

### Option A: Quick CLI test (no Telegram token needed)

```powershell
python cli_test.py --batch
# or interactive mode:
python cli_test.py
```

The first run downloads `paraphrase-multilingual-MiniLM-L12-v2` (~470 MB) and caches the computed FAQ embeddings in `data/embeddings_cache.npz` for fast restarts.

### Option B: Student Web Chat Demo + Staff Admin Panel

```powershell
python admin_app.py
```

- Student Web Chat Demo: `http://127.0.0.1:5050/`
- Staff Admin Panel: `http://127.0.0.1:5050/admin`

From `/admin`, staff can:
- Add, edit, or delete FAQs (with English, Tenglish, and Telugu phrasings)
- Upload/download CSV files (UTF-8) for bulk updates
- View 👍/👎 helpfulness counts (FAQs with more 👎 than 👍 are flagged **Needs Review**)
- View PII-scrubbed unanswered queries and convert them into FAQs with one click
- Click **Rebuild Embeddings Index Now** (the bot also auto-rebuilds when `faqs.json` changes)

### Option C: Telegram Bot

```powershell
python bot.py
```

Available Telegram commands:
- `/start` — Welcome message & category buttons
- `/categories` — Browse all 50 official FAQs by category
- `/privacy` — Privacy guarantee
- `/help` — Usage guide
- `/reload` — Staff-only command to rebuild embeddings immediately

---

## Tuning Match Accuracy

In `.env`, adjust `SIMILARITY_THRESHOLD` (default `0.48`):
- **Raise it** (e.g., `0.55`) if the bot answers loosely related questions instead of saying `Please contact the office.`
- **Lower it** (e.g., `0.42`) if valid Tenglish/Telugu paraphrases fall back too often.
- Even better: add common student phrasings to `alternate_phrasings` for that FAQ in `/admin`!

## Notes on Unverified Environment

Shell execution was not permitted during file generation, so please run `python -m py_compile config.py privacy.py faq_store.py semantic_engine.py bot.py admin_app.py cli_test.py` and `python cli_test.py --batch` locally after installing `requirements.txt` to verify everything in your Python environment.

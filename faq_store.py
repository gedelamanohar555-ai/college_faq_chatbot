"""Storage helpers for official FAQs, anonymous feedback, and unanswered queries.

No student identifiers (Telegram user IDs, usernames, phone numbers, emails, etc.)
are ever saved to disk.
"""

from __future__ import annotations

import csv
import io
import json
import os
import tempfile
import threading
from datetime import date, datetime, timezone
from pathlib import Path
from typing import Any, Dict, List

from config import (
    FAQS_PATH,
    FEEDBACK_PATH,
    LOG_UNANSWERED_QUERIES,
    SOURCE_FAQS_PATH,
    UNANSWERED_PATH,
)
from privacy import sanitize_for_log

_LOCK = threading.Lock()


def _atomic_write_json(path: Path, data: Any) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    fd, tmp_name = tempfile.mkstemp(dir=str(path.parent), suffix=".tmp")
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as tmp_file:
            json.dump(data, tmp_file, ensure_ascii=False, indent=2)
        os.replace(tmp_name, path)
    except Exception:
        if os.path.exists(tmp_name):
            os.remove(tmp_name)
        raise


def _read_json(path: Path, default: Any) -> Any:
    if not path.exists():
        return default
    with path.open("r", encoding="utf-8") as f:
        return json.load(f)


def normalize_faq(item: Dict[str, Any], fallback_id: str | None = None) -> Dict[str, Any]:
    """Validate and normalize a single FAQ dictionary."""
    faq_id = str(item.get("id") or fallback_id or "").strip()
    if not faq_id:
        raise ValueError("FAQ 'id' is required.")

    question = str(item.get("question") or "").strip()
    answer = str(item.get("answer") or "").strip()
    if not question or not answer:
        raise ValueError(f"FAQ '{faq_id}' must include both 'question' and 'answer'.")

    raw_alts = item.get("alternate_phrasings") or []
    if isinstance(raw_alts, str):
        alts = [p.strip() for p in raw_alts.replace("\n", "|").split("|") if p.strip()]
    else:
        alts = [str(p).strip() for p in raw_alts if str(p).strip()]

    return {
        "id": faq_id,
        "category": str(item.get("category") or "General & Rules").strip(),
        "question": question,
        "alternate_phrasings": alts,
        "answer": answer,
        "source": str(item.get("source") or "College Office Document").strip(),
        "last_updated": str(item.get("last_updated") or date.today().isoformat()).strip(),
    }


def load_faqs() -> List[Dict[str, Any]]:
    with _LOCK:
        target = FAQS_PATH if FAQS_PATH.exists() else SOURCE_FAQS_PATH
        data = _read_json(target, [])
    return [normalize_faq(item, fallback_id=f"FAQ-{idx:03d}") for idx, item in enumerate(data, 1)]


def save_faqs(faqs: List[Dict[str, Any]]) -> None:
    seen_ids = set()
    normalized: List[Dict[str, Any]] = []
    for idx, item in enumerate(faqs, 1):
        entry = normalize_faq(item, fallback_id=f"FAQ-{idx:03d}")
        if entry["id"] in seen_ids:
            raise ValueError(f"Duplicate FAQ ID detected: {entry['id']}")
        seen_ids.add(entry["id"])
        normalized.append(entry)
    with _LOCK:
        _atomic_write_json(FAQS_PATH, normalized)


def next_faq_id(faqs: List[Dict[str, Any]]) -> str:
    max_num = 0
    for faq in faqs:
        parts = faq["id"].split("-")
        if len(parts) == 2 and parts[0].upper() == "FAQ" and parts[1].isdigit():
            max_num = max(max_num, int(parts[1]))
    return f"FAQ-{max_num + 1:03d}"


def upsert_faq(item: Dict[str, Any]) -> Dict[str, Any]:
    faqs = load_faqs()
    if not str(item.get("id") or "").strip():
        item = {**item, "id": next_faq_id(faqs)}
    item["last_updated"] = date.today().isoformat()
    entry = normalize_faq(item)

    for idx, existing in enumerate(faqs):
        if existing["id"] == entry["id"]:
            faqs[idx] = entry
            save_faqs(faqs)
            return entry

    faqs.append(entry)
    save_faqs(faqs)
    return entry


def delete_faq(faq_id: str) -> bool:
    faqs = load_faqs()
    remaining = [f for f in faqs if f["id"] != faq_id]
    if len(remaining) == len(faqs):
        return False
    save_faqs(remaining)
    return True


def export_faqs_csv() -> str:
    faqs = load_faqs()
    buf = io.StringIO()
    writer = csv.DictWriter(
        buf,
        fieldnames=["id", "category", "question", "alternate_phrasings", "answer", "source", "last_updated"],
    )
    writer.writeheader()
    for faq in faqs:
        row = dict(faq)
        row["alternate_phrasings"] = "|".join(faq.get("alternate_phrasings", []))
        writer.writerow(row)
    return buf.getvalue()


def import_faqs_csv(csv_text: str, replace: bool = False) -> int:
    reader = csv.DictReader(io.StringIO(csv_text.lstrip("\ufeff")))
    required_cols = {"question", "answer"}
    if not reader.fieldnames or not required_cols.issubset({c.strip() for c in reader.fieldnames}):
        raise ValueError("CSV must contain at least 'question' and 'answer' columns.")

    existing = [] if replace else load_faqs()
    by_id = {f["id"]: f for f in existing}
    imported_count = 0

    for row in reader:
        cleaned_row = {k.strip(): (v or "").strip() for k, v in row.items() if k}
        if not cleaned_row.get("question") or not cleaned_row.get("answer"):
            continue
        if not cleaned_row.get("id"):
            cleaned_row["id"] = next_faq_id(list(by_id.values()))
        cleaned_row.setdefault("last_updated", date.today().isoformat())
        entry = normalize_faq(cleaned_row)
        by_id[entry["id"]] = entry
        imported_count += 1

    if imported_count == 0:
        raise ValueError("No valid FAQ rows found in CSV.")

    save_faqs(list(by_id.values()))
    return imported_count


# --- Anonymous Feedback ("Was this helpful?") ---

def record_feedback(faq_id: str, helpful: bool) -> Dict[str, int]:
    """Increment anonymous helpful/not-helpful counters for an FAQ ID.

    Stores zero personal data—no user IDs, names, or message contents.
    """
    with _LOCK:
        data: Dict[str, Dict[str, Any]] = _read_json(FEEDBACK_PATH, {})
        bucket = data.setdefault(faq_id, {"helpful": 0, "not_helpful": 0, "last_feedback_date": ""})
        key = "helpful" if helpful else "not_helpful"
        bucket[key] = int(bucket.get(key, 0)) + 1
        bucket["last_feedback_date"] = date.today().isoformat()
        _atomic_write_json(FEEDBACK_PATH, data)
        return {"helpful": bucket["helpful"], "not_helpful": bucket["not_helpful"]}


def load_feedback() -> Dict[str, Dict[str, Any]]:
    with _LOCK:
        return _read_json(FEEDBACK_PATH, {})


# --- Anonymous Unanswered Queries (PII-scrubbed) ---

def record_unanswered_query(raw_query: str) -> bool:
    """Optionally log a PII-free unanswered question so staff know what to add next."""
    if not LOG_UNANSWERED_QUERIES:
        return False
    safe_query = sanitize_for_log(raw_query)
    if not safe_query:
        return False

    with _LOCK:
        items: List[Dict[str, Any]] = _read_json(UNANSWERED_PATH, [])
        key = safe_query.lower()
        for item in items:
            if item.get("query", "").lower() == key:
                item["count"] = int(item.get("count", 1)) + 1
                item["last_seen"] = datetime.now(timezone.utc).date().isoformat()
                _atomic_write_json(UNANSWERED_PATH, items)
                return True

        items.append(
            {
                "query": safe_query,
                "count": 1,
                "last_seen": datetime.now(timezone.utc).date().isoformat(),
            }
        )
        # Keep only the latest 200 unique unanswered queries
        if len(items) > 200:
            items = items[-200:]
        _atomic_write_json(UNANSWERED_PATH, items)
        return True


def load_unanswered() -> List[Dict[str, Any]]:
    with _LOCK:
        items = _read_json(UNANSWERED_PATH, [])
    return sorted(items, key=lambda x: (-int(x.get("count", 1)), x.get("last_seen", "")))


def clear_unanswered_query(query_text: str) -> bool:
    with _LOCK:
        items = _read_json(UNANSWERED_PATH, [])
        kept = [i for i in items if i.get("query", "").lower() != query_text.strip().lower()]
        if len(kept) == len(items):
            return False
        _atomic_write_json(UNANSWERED_PATH, kept)
        return True

"""Local CLI tester for the College FAQ Chatbot (no Telegram token required).

Usage:
  python cli_test.py           # Interactive Q&A session
  python cli_test.py --batch   # Run sample English, Tenglish, Telugu, unknown & PII tests
"""

from __future__ import annotations

import sys

from config import FALLBACK_MESSAGE, PRIVACY_WARNING
from privacy import check_for_pii
from semantic_engine import SemanticFAQEngine

SAMPLE_TESTS = [
    ("English paraphrase", "When is the deadline to pay my tuition?"),
    ("Tenglish query", "fee last date eppudu"),
    ("Tenglish certificate", "bonafide certificate ela tisukovali"),
    ("Telugu query", "హాస్టల్ మెస్ టైమింగ్స్ ఏంటి"),
    ("Unknown question (should fallback)", "Can I bring my pet unicorn to the football stadium?"),
    ("Privacy test (Aadhaar)", "My Aadhaar number is 1234 5678 9012, can you check my scholarship?"),
    ("Privacy test (Password)", "My portal password is secret123, please help me log in"),
]


def answer_once(engine: SemanticFAQEngine, query: str) -> None:
    print(f"\nQ: {query}")
    pii = check_for_pii(query)
    if pii.contains_pii:
        print(f"A: [PRIVACY BLOCKED: {', '.join(pii.detected_types)}] {PRIVACY_WARNING}")
        return

    res = engine.search(query)
    if res.matched and res.faq:
        print(f"A: [{res.faq['id']} | score={res.score:.3f}] {res.faq['question']}")
        print(f"   {res.faq['answer']}")
        print(f"   Source: {res.faq['source']} (Updated: {res.faq['last_updated']})")
    else:
        print(f"A: [NO MATCH | best_score={res.score:.3f}] {FALLBACK_MESSAGE}")


def main() -> None:
    engine = SemanticFAQEngine()
    print("Loading official FAQs & multilingual embeddings (first run downloads the model)...")
    count = engine.ensure_loaded()
    print(f"Loaded {count} official FAQs.")

    if "--batch" in sys.argv:
        for label, query in SAMPLE_TESTS:
            print(f"\n--- {label} ---")
            answer_once(engine, query)
        return

    print("\nType a question in English, Telugu, or Tenglish (type 'exit' to quit).")
    while True:
        try:
            q = input("\nYou: ").strip()
        except (EOFError, KeyboardInterrupt):
            print("\nGoodbye!")
            break
        if q.lower() in {"exit", "quit"}:
            break
        if q:
            answer_once(engine, q)


if __name__ == "__main__":
    main()

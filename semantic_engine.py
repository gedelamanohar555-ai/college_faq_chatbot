"""Multilingual FAQ search engine with automatic serverless fallback.

Solves:
- Limitation 01 (Hallucinations): Returns ONLY verified official FAQ answers when
  similarity >= threshold. Otherwise returns FALLBACK_MESSAGE ("Please contact the office.").
- Limitation 02 (Stale documents): Computes a SHA-256 fingerprint of faqs.json and
  automatically rebuilds its index whenever staff update documents.
- Limitation 03 (Paraphrases & Telugu/English mix):
  - When `sentence-transformers` + `numpy` are installed (local / Render / Docker),
    uses `paraphrase-multilingual-MiniLM-L12-v2` multi-vector embeddings.
  - On lightweight serverless hosts (like Vercel, where PyTorch exceeds bundle limits),
    automatically uses a built-in pure-Python hybrid word + character n-gram TF-IDF
    cosine similarity matcher that supports English, Telugu script, and Tenglish.
"""

from __future__ import annotations

import hashlib
import importlib.util
import json
import logging
import math
import re
import threading
from collections import Counter
from dataclasses import dataclass
from typing import Any, Dict, List, Optional

from config import (
    CACHE_META_PATH,
    CACHE_NPZ_PATH,
    EMBEDDING_MODEL,
    FALLBACK_MESSAGE,
    SIMILARITY_THRESHOLD,
)
from faq_store import load_faqs

logger = logging.getLogger(__name__)

_WORD_RE = re.compile(r"[\w\u0C00-\u0C7F]+", re.UNICODE)
_STOPWORDS = {
    # English filler & generic college words
    "a", "an", "the", "is", "are", "was", "were", "am", "be", "been",
    "to", "of", "in", "on", "at", "for", "from", "by", "with", "about",
    "do", "does", "did", "can", "could", "should", "would", "will", "shall",
    "how", "what", "when", "where", "which", "who", "whom", "whose",
    "i", "me", "my", "we", "our", "you", "your", "it", "its", "this", "that",
    "and", "or", "if", "as", "into", "get", "please", "tell", "give", "know",
    "need", "want", "have", "has", "any", "info", "information", "details",
    "college", "campus", "student", "students", "university", "here", "there",
    # Tenglish filler words
    "lo", "ye", "emi", "yemi", "vunnay", "unnay", "unnayi", "unda", "undi",
    "undha", "na", "naku", "naa", "maa", "manaku", "cheppandi", "cheppu",
    "kosam", "gurinchi", "ki", "ku", "ni", "nu", "ga", "ayithe", "ente",
    # Telugu common filler words
    "ఏంటి", "ఎలా", "ఎక్కడ", "ఎప్పుడు", "ఉందా", "ఉంది", "ఉన్నాయి", "గురించి", "కోసం", "కాలేజీ",
}

# Lightweight synonyms for serverless TF-IDF mode (handles common student paraphrases)
_SYNONYMS = {
    "deadline": "last date",
    "due": "last date",
    "tuition": "fee fees",
    "fees": "fee",
    "paying": "pay payment",
    "paid": "pay payment",
    "kattali": "pay fee",
    "eppudu": "when",
    "ekkada": "where",
    "enti": "what",
    "entha": "amount",
    "ela": "how",
    "tisukovali": "apply collect",
    "teeskavali": "apply collect",
    "schedule": "timetable",
    "timings": "time timings",
    "time": "timings",
    "curfew": "gate closing curfew",
    "admit": "hall ticket",
    "backlog": "supplementary",
    "supply": "supplementary",
    "study": "bonafide",
    "food": "mess",
    "sick": "medical",
    "ill": "medical",
    "absent": "leave attendance",
    "penalty": "fine late",
    "lost": "lose poindi duplicate",
    "id": "id card identity",
}


@dataclass
class MatchResult:
    matched: bool
    score: float
    faq: Optional[Dict[str, Any]] = None
    matched_text: Optional[str] = None
    alternatives: Optional[List[tuple[Dict[str, Any], float]]] = None


def _has_neural_backend() -> bool:
    return (
        importlib.util.find_spec("numpy") is not None
        and importlib.util.find_spec("sentence_transformers") is not None
    )


def _content_words(text: str) -> set[str]:
    """Return non-stopword content tokens (plus synonym expansions)."""
    words = _WORD_RE.findall(text.lower().strip())
    content: set[str] = set()
    for w in words:
        if w in _STOPWORDS or len(w) <= 1:
            continue
        content.add(w)
        if w in _SYNONYMS:
            for syn in _SYNONYMS[w].split():
                if syn not in _STOPWORDS and len(syn) > 1:
                    content.add(syn)
    return content


def _tokenize_hybrid(text: str) -> Counter[str]:
    """Build weighted word + light character n-gram features for English, Tenglish, and Telugu."""
    cleaned = " ".join(text.lower().strip().split())
    words = _WORD_RE.findall(cleaned)
    features: Counter[str] = Counter()

    expanded_words: List[str] = []
    for w in words:
        if w in _STOPWORDS or len(w) <= 1:
            continue
        expanded_words.append(w)
        features[f"w:{w}"] += 2.6
        if w in _SYNONYMS:
            for syn in _SYNONYMS[w].split():
                if syn not in _STOPWORDS and len(syn) > 1:
                    features[f"w:{syn}"] += 1.5

    # Light character n-grams only on content words (prevents suffix collisions like placements/installments)
    for w in expanded_words:
        if len(w) >= 4:
            for i in range(len(w) - 3 + 1):
                features[f"c3:{w[i:i+3]}"] += 0.14

    return features


class SemanticFAQEngine:
    """Multilingual FAQ search engine (neural embeddings when available, pure-Python TF-IDF on Vercel)."""

    def __init__(
        self,
        model_name: str = EMBEDDING_MODEL,
        threshold: float = SIMILARITY_THRESHOLD,
    ) -> None:
        self.model_name = model_name
        self.threshold = threshold
        self._lock = threading.RLock()
        self._use_neural = _has_neural_backend()
        self.backend_name = "sentence-transformers" if self._use_neural else "lite-tfidf"
        self._lite_threshold = max(threshold, 0.62)
        self._model = None

        self.faqs: List[Dict[str, Any]] = []
        self._phrase_embeddings = None
        self._phrase_to_faq_idx: List[int] = []
        self._phrase_texts: List[str] = []
        self._phrase_content_words: List[set[str]] = []
        self._current_fingerprint: Optional[str] = None

        # Pure-Python TF-IDF state
        self._idf: Dict[str, float] = {}
        self._max_idf: float = 1.0
        self._phrase_tfidf: List[Dict[str, float]] = []

    def _get_model(self):
        if not self._use_neural:
            return None
        if self._model is None:
            from sentence_transformers import SentenceTransformer

            logger.info("Loading embedding model: %s", self.model_name)
            self._model = SentenceTransformer(self.model_name)
        return self._model

    @staticmethod
    def _compute_fingerprint(faqs: List[Dict[str, Any]], backend_key: str) -> str:
        payload = json.dumps(
            {"backend": backend_key, "faqs": faqs},
            ensure_ascii=False,
            sort_keys=True,
        ).encode("utf-8")
        return hashlib.sha256(payload).hexdigest()

    def _build_phrases(self, faqs: List[Dict[str, Any]]) -> tuple[List[str], List[int]]:
        texts: List[str] = []
        owners: List[int] = []
        for idx, faq in enumerate(faqs):
            texts.append(faq["question"])
            owners.append(idx)
            for alt in faq.get("alternate_phrasings", []):
                if alt.strip():
                    texts.append(alt.strip())
                    owners.append(idx)
        return texts, owners

    def _build_lite_index(self, texts: List[str]) -> None:
        raw_counters = [_tokenize_hybrid(t) for t in texts]
        self._phrase_content_words = [_content_words(t) for t in texts]
        doc_freq: Counter[str] = Counter()
        for cnt in raw_counters:
            for term in cnt.keys():
                doc_freq[term] += 1

        n_docs = max(len(raw_counters), 1)
        self._idf = {
            term: math.log((1.0 + n_docs) / (1.0 + df)) + 1.0
            for term, df in doc_freq.items()
        }
        # Out-of-vocabulary query words are rare topic words (e.g. "placements", "parking", "fest")
        self._max_idf = math.log((1.0 + n_docs) / 1.0) + 1.0

        vectors: List[Dict[str, float]] = []
        for cnt in raw_counters:
            vec = {term: (weight * self._idf[term]) for term, weight in cnt.items()}
            norm = math.sqrt(sum(v * v for v in vec.values())) or 1.0
            vectors.append({term: v / norm for term, v in vec.items()})
        self._phrase_tfidf = vectors

    def ensure_loaded(self, force_rebuild: bool = False) -> int:
        with self._lock:
            faqs = load_faqs()
            backend_key = self.model_name if self._use_neural else "lite-tfidf-v1"
            fingerprint = self._compute_fingerprint(faqs, backend_key)

            if not force_rebuild and self._current_fingerprint == fingerprint and self.faqs:
                return len(self.faqs)

            self.faqs = faqs
            if not faqs:
                self._phrase_embeddings = None
                self._phrase_tfidf = []
                self._phrase_to_faq_idx = []
                self._phrase_texts = []
                self._current_fingerprint = fingerprint
                return 0

            texts, owners = self._build_phrases(faqs)

            if not self._use_neural:
                self._build_lite_index(texts)
                self._phrase_to_faq_idx = owners
                self._phrase_texts = texts
                self._current_fingerprint = fingerprint
                logger.info("Built lightweight TF-IDF index for %d FAQs (%d phrases).", len(faqs), len(texts))
                return len(self.faqs)

            import numpy as np

            # Try loading cached embeddings if fingerprint matches
            if not force_rebuild and CACHE_NPZ_PATH.exists() and CACHE_META_PATH.exists():
                try:
                    meta = json.loads(CACHE_META_PATH.read_text(encoding="utf-8"))
                    if meta.get("fingerprint") == fingerprint:
                        cached = np.load(CACHE_NPZ_PATH)
                        self._phrase_embeddings = cached["embeddings"].astype(np.float32)
                        self._phrase_to_faq_idx = meta["owners"]
                        self._phrase_texts = meta["texts"]
                        self._current_fingerprint = fingerprint
                        logger.info("Loaded cached embeddings for %d FAQs (%d phrases).", len(faqs), len(self._phrase_texts))
                        return len(self.faqs)
                except Exception as exc:
                    logger.warning("Failed to load embedding cache, rebuilding: %s", exc)

            model = self._get_model()
            logger.info("Encoding %d phrases across %d FAQs...", len(texts), len(faqs))
            embeddings = model.encode(
                texts,
                convert_to_numpy=True,
                normalize_embeddings=True,
                show_progress_bar=False,
            ).astype(np.float32)

            self._phrase_embeddings = embeddings
            self._phrase_to_faq_idx = owners
            self._phrase_texts = texts
            self._current_fingerprint = fingerprint

            try:
                CACHE_NPZ_PATH.parent.mkdir(parents=True, exist_ok=True)
                np.savez_compressed(CACHE_NPZ_PATH, embeddings=embeddings)
                CACHE_META_PATH.write_text(
                    json.dumps(
                        {
                            "fingerprint": fingerprint,
                            "model": self.model_name,
                            "owners": owners,
                            "texts": texts,
                        },
                        ensure_ascii=False,
                    ),
                    encoding="utf-8",
                )
            except Exception as exc:
                logger.warning("Could not save embedding cache: %s", exc)

            logger.info("Built embedding index for %d FAQs (%d phrases).", len(faqs), len(texts))
            return len(self.faqs)

    def reload(self) -> int:
        return self.ensure_loaded(force_rebuild=True)

    def _search_lite(self, query: str) -> List[float]:
        q_content = _content_words(query)
        if not q_content:
            return [0.0] * len(self._phrase_tfidf)

        cnt = _tokenize_hybrid(query)
        q_vec = {
            term: weight * self._idf.get(term, self._max_idf)
            for term, weight in cnt.items()
        }
        norm = math.sqrt(sum(v * v for v in q_vec.values())) or 1.0
        q_vec = {term: v / norm for term, v in q_vec.items()}

        scores: List[float] = []
        for idx, d_vec in enumerate(self._phrase_tfidf):
            p_content = self._phrase_content_words[idx] if idx < len(self._phrase_content_words) else set()
            overlap = q_content & p_content
            # Require at least one exact content-word match to prevent unrelated suffix collisions
            if not overlap:
                scores.append(0.0)
                continue
            # Cosine similarity on sparse normalized dicts
            if len(q_vec) <= len(d_vec):
                s = sum(val * d_vec.get(term, 0.0) for term, val in q_vec.items())
            else:
                s = sum(val * q_vec.get(term, 0.0) for term, val in d_vec.items())
            # Also require good coverage of the user's real content words
            coverage = len(overlap) / len(q_content)
            if coverage < 0.5 and len(q_content) >= 2:
                s *= 0.55
            scores.append(float(s))
        return scores

    def search(self, query: str, top_k: int = 3) -> MatchResult:
        cleaned = (query or "").strip()
        if not cleaned:
            return MatchResult(matched=False, score=0.0)

        with self._lock:
            self.ensure_loaded()
            if not self.faqs:
                return MatchResult(matched=False, score=0.0)

            if self._use_neural:
                import numpy as np

                model = self._get_model()
                query_vec = model.encode(
                    [cleaned],
                    convert_to_numpy=True,
                    normalize_embeddings=True,
                    show_progress_bar=False,
                )[0].astype(np.float32)
                scores = (self._phrase_embeddings @ query_vec).tolist()
                active_threshold = self.threshold
            else:
                scores = self._search_lite(cleaned)
                active_threshold = self._lite_threshold

            best_by_faq: Dict[int, tuple[float, str]] = {}
            for phrase_idx, score_val in enumerate(scores):
                faq_idx = self._phrase_to_faq_idx[phrase_idx]
                s = float(score_val)
                prev = best_by_faq.get(faq_idx)
                if prev is None or s > prev[0]:
                    best_by_faq[faq_idx] = (s, self._phrase_texts[phrase_idx])

            ranked = sorted(best_by_faq.items(), key=lambda item: item[1][0], reverse=True)
            best_faq_idx, (best_score, best_phrase) = ranked[0]
            best_faq = self.faqs[best_faq_idx]

            alternatives = [
                (self.faqs[idx], sc)
                for idx, (sc, _) in ranked[1 : top_k + 1]
                if sc >= max(0.25, active_threshold - 0.12)
            ]

            if best_score >= active_threshold:
                return MatchResult(
                    matched=True,
                    score=best_score,
                    faq=best_faq,
                    matched_text=best_phrase,
                    alternatives=alternatives,
                )

            return MatchResult(
                matched=False,
                score=best_score,
                faq=None,
                matched_text=best_phrase,
                alternatives=alternatives,
            )

    def get_categories(self) -> List[str]:
        self.ensure_loaded()
        return sorted({faq["category"] for faq in self.faqs})

    def get_faqs_by_category(self, category: str) -> List[Dict[str, Any]]:
        self.ensure_loaded()
        return [faq for faq in self.faqs if faq["category"].lower() == category.lower()]

    def get_faq_by_id(self, faq_id: str) -> Optional[Dict[str, Any]]:
        self.ensure_loaded()
        for faq in self.faqs:
            if faq["id"] == faq_id:
                return faq
        return None


def format_official_answer(faq: Dict[str, Any]) -> str:
    return (
        f"*{faq['question']}*\n\n"
        f"{faq['answer']}\n\n"
        f"_Source: {faq['source']} (Updated: {faq['last_updated']})_"
    )


def format_fallback_reply() -> str:
    return FALLBACK_MESSAGE

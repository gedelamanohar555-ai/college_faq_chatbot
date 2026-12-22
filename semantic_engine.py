"""Multilingual sentence-embedding FAQ search engine.

Solves:
- Limitation 01 (Hallucinations): Returns ONLY verified official FAQ answers when
  cosine similarity >= SIMILARITY_THRESHOLD. Otherwise returns FALLBACK_MESSAGE.
- Limitation 02 (Stale documents): Computes a SHA-256 fingerprint of faqs.json and
  automatically rebuilds embeddings whenever staff update documents.
- Limitation 03 (Paraphrases & Telugu/English mix): Uses a multilingual sentence
  transformer with multi-vector matching over canonical questions + Telugu/Tenglish
  alternate phrasings.
"""

from __future__ import annotations

import hashlib
import json
import logging
import threading
from dataclasses import dataclass
from typing import Any, Dict, List, Optional

import numpy as np

from config import (
    CACHE_META_PATH,
    CACHE_NPZ_PATH,
    EMBEDDING_MODEL,
    FALLBACK_MESSAGE,
    FAQS_PATH,
    SIMILARITY_THRESHOLD,
)
from faq_store import load_faqs

logger = logging.getLogger(__name__)


@dataclass
class MatchResult:
    matched: bool
    score: float
    faq: Optional[Dict[str, Any]] = None
    matched_text: Optional[str] = None
    alternatives: Optional[List[tuple[Dict[str, Any], float]]] = None


class SemanticFAQEngine:
    """In-memory + disk-cached multilingual embedding index for official FAQs."""

    def __init__(
        self,
        model_name: str = EMBEDDING_MODEL,
        threshold: float = SIMILARITY_THRESHOLD,
    ) -> None:
        self.model_name = model_name
        self.threshold = threshold
        self._lock = threading.RLock()
        self._model = None

        self.faqs: List[Dict[str, Any]] = []
        self._phrase_embeddings: Optional[np.ndarray] = None
        self._phrase_to_faq_idx: List[int] = []
        self._phrase_texts: List[str] = []
        self._current_fingerprint: Optional[str] = None

    def _get_model(self):
        if self._model is None:
            from sentence_transformers import SentenceTransformer

            logger.info("Loading embedding model: %s", self.model_name)
            self._model = SentenceTransformer(self.model_name)
        return self._model

    @staticmethod
    def _compute_fingerprint(faqs: List[Dict[str, Any]], model_name: str) -> str:
        payload = json.dumps(
            {"model": model_name, "faqs": faqs},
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

    def ensure_loaded(self, force_rebuild: bool = False) -> int:
        """Load FAQs and build/reload embeddings if faqs.json changed."""
        with self._lock:
            faqs = load_faqs()
            fingerprint = self._compute_fingerprint(faqs, self.model_name)

            if not force_rebuild and self._current_fingerprint == fingerprint and self._phrase_embeddings is not None:
                return len(self.faqs)

            # Try loading cached embeddings if fingerprint matches
            if not force_rebuild and CACHE_NPZ_PATH.exists() and CACHE_META_PATH.exists():
                try:
                    meta = json.loads(CACHE_META_PATH.read_text(encoding="utf-8"))
                    if meta.get("fingerprint") == fingerprint:
                        cached = np.load(CACHE_NPZ_PATH)
                        self._phrase_embeddings = cached["embeddings"].astype(np.float32)
                        self._phrase_to_faq_idx = meta["owners"]
                        self._phrase_texts = meta["texts"]
                        self.faqs = faqs
                        self._current_fingerprint = fingerprint
                        logger.info("Loaded cached embeddings for %d FAQs (%d phrases).", len(faqs), len(self._phrase_texts))
                        return len(self.faqs)
                except Exception as exc:
                    logger.warning("Failed to load embedding cache, rebuilding: %s", exc)

            self.faqs = faqs
            if not faqs:
                self._phrase_embeddings = np.zeros((0, 1), dtype=np.float32)
                self._phrase_to_faq_idx = []
                self._phrase_texts = []
                self._current_fingerprint = fingerprint
                return 0

            texts, owners = self._build_phrases(faqs)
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

            # Persist cache for fast restarts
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

    def search(self, query: str, top_k: int = 3) -> MatchResult:
        """Find the best matching official FAQ for a student question."""
        cleaned = (query or "").strip()
        if not cleaned:
            return MatchResult(matched=False, score=0.0)

        with self._lock:
            self.ensure_loaded()
            if not self.faqs or self._phrase_embeddings is None or self._phrase_embeddings.shape[0] == 0:
                return MatchResult(matched=False, score=0.0)

            model = self._get_model()
            query_vec = model.encode(
                [cleaned],
                convert_to_numpy=True,
                normalize_embeddings=True,
                show_progress_bar=False,
            )[0].astype(np.float32)

            # Because embeddings are L2-normalized, dot product == cosine similarity
            scores = self._phrase_embeddings @ query_vec

            # Aggregate best phrase score per FAQ (multi-vector matching)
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
                if sc >= max(0.35, self.threshold - 0.12)
            ]

            if best_score >= self.threshold:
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
    """Format an official verified FAQ answer with source attribution."""
    return (
        f"*{faq['question']}*\n\n"
        f"{faq['answer']}\n\n"
        f"_Source: {faq['source']} (Updated: {faq['last_updated']})_"
    )


def format_fallback_reply() -> str:
    """Strict non-hallucinating fallback required when no official match is confident."""
    return FALLBACK_MESSAGE

"""BM25 Lexical retrieval layer for exact keyword matches."""

import heapq
import math
import re
import threading
from collections import Counter

from velune.retrieval.schemas import RetrievalDocument, RetrievalHit, RetrievalSource

_WORD_RE = re.compile(r"\w+")
# camelCase / PascalCase / ALLCAPS hump splitter, applied per underscore-chunk.
_HUMP_RE = re.compile(r"[A-Z]+(?![a-z])|[A-Z]?[a-z0-9]+")

_STOP_WORDS = {
    "a",
    "an",
    "the",
    "and",
    "or",
    "but",
    "if",
    "then",
    "else",
    "to",
    "of",
    "in",
    "for",
    "on",
    "with",
    "at",
    "by",
    "from",
    "is",
    "this",
    "that",
}


class BM25Retriever:
    """Retrieves context using BM25 exact keyword lexical indexing."""

    def __init__(self) -> None:
        self.documents: list[RetrievalDocument] = []
        self._postings: dict[str, dict[int, int]] = {}
        self._lengths: list[int] = []
        self._total_length = 0
        self._idf: dict[str, float] | None = None
        self._lock = threading.Lock()

    @property
    def index_size(self) -> int:
        return len(self.documents)

    def add_documents(self, docs: list[RetrievalDocument]) -> None:
        self.add_documents_batch(docs)

    def add_documents_batch(self, docs: list[RetrievalDocument]) -> None:
        """Keep one frequency per term and document, without retaining token lists."""
        with self._lock:
            for doc in docs:
                tokens = self._tokenize(doc.content)
                index = len(self.documents)
                self.documents.append(doc)
                self._lengths.append(len(tokens))
                self._total_length += len(tokens)
                for term, frequency in Counter(tokens).items():
                    self._postings.setdefault(term, {})[index] = frequency
                self._idf = None

    def _weights(self) -> dict[str, float]:
        """Okapi IDF with the previous scorer's epsilon of 0.25 for common terms."""
        if self._idf is None:
            count = len(self.documents)
            weights = {
                term: math.log(count - len(rows) + 0.5) - math.log(len(rows) + 0.5)
                for term, rows in self._postings.items()
            }
            floor = 0.25 * (sum(weights.values()) / len(weights)) if weights else 0.0
            for term, value in weights.items():
                if value < 0:
                    weights[term] = floor
            self._idf = weights
        return self._idf

    def retrieve(
        self, query: str, top_k: int = 10, namespace: str | None = None
    ) -> list[RetrievalHit]:
        """Score only matching postings. Break ties by distinct overlap, then insertion order."""
        tokens = self._tokenize(query)
        if not tokens or top_k <= 0:
            return []
        scores: dict[int, float] = {}
        overlap: Counter[int] = Counter()
        with self._lock:
            if not self._total_length:
                return []
            weights = self._weights()
            average = self._total_length / len(self.documents)
            seen: set[str] = set()
            for term in tokens:
                rows = self._postings.get(term)
                if not rows:
                    continue
                first = term not in seen
                seen.add(term)
                for index, frequency in rows.items():
                    if namespace and self.documents[index].namespace != namespace:
                        continue
                    if first:
                        overlap[index] += 1
                    # BM25 with k1 = 1.5 and b = 0.75. Repeated query terms
                    # add to the score but only count once for tie breaking.
                    norm = 1.5 * (0.25 + 0.75 * self._lengths[index] / average)
                    contribution = weights[term] * (frequency * 2.5 / (frequency + norm))
                    scores[index] = scores.get(index, 0.0) + contribution

        # Zero and negative IDF still identify matches in tiny workspaces.
        best = heapq.nlargest(top_k, scores, key=lambda i: (scores[i], overlap[i], -i))
        return [
            RetrievalHit(
                document=self.documents[index],
                score=max(0.0, scores[index]),
                source=RetrievalSource.LEXICAL,
                rank=rank,
            )
            for rank, index in enumerate(best, 1)
        ]

    def _tokenize(self, text: str) -> list[str]:
        """Alphanumeric tokenization with identifier subword expansion.

        Each identifier is emitted whole (lowercased) *and* split on
        underscore/camelCase boundaries, so the natural-language query
        "list users" reaches ``list_users`` and ``listUsers`` alike. Index
        and query sides share this method, so the vocabularies always agree.
        """
        tokens: list[str] = []
        for word in _WORD_RE.findall(text):
            lower = word.lower()
            if len(lower) <= 1 or lower in _STOP_WORDS:
                continue
            tokens.append(lower)
            parts = [p.lower() for chunk in word.split("_") for p in _HUMP_RE.findall(chunk)]
            if len(parts) > 1:
                tokens.extend(p for p in parts if len(p) > 1 and p not in _STOP_WORDS)
        return tokens

"""Ranking contracts for the dependency-free lexical index."""

import math

import pytest

from velune.retrieval.keyword import BM25Retriever
from velune.retrieval.schemas import RetrievalDocument


def doc(name, content, namespace="default"):
    return RetrievalDocument(id=name, content=content, namespace=namespace)


def test_sparse_scores_match_okapi_after_incremental_additions():
    search = BM25Retriever()
    search.add_documents_batch([doc("empty", "a the of")])
    assert search.retrieve("rare") == []
    search.add_documents_batch([doc("one", "rare rare")])
    assert search.retrieve("rare")[0].score == 0
    search.add_documents_batch([doc("two", "common"), doc("three", "common")])
    (hit,) = search.retrieve("rare rare")
    # N=4, df=1, average length=1, term frequency=2, query frequency=2.
    expected = 2 * math.log(3.5 / 1.5) * 5 / (2 + 1.5 * (0.25 + 0.75 * 2))
    assert hit.score == pytest.approx(expected)
    assert hit.rank == 1


def test_ties_follow_distinct_overlap_then_insertion_even_for_reversed_query():
    search = BM25Retriever()
    search.add_documents_batch(
        [
            doc("first", "alpha"),
            doc("second", "beta"),
            doc("both", "alpha beta", "other"),
            doc("none", "gamma"),
        ]
    )
    assert [h.document.id for h in search.retrieve("beta alpha beta")] == [
        "both",
        "first",
        "second",
    ]
    assert [h.document.id for h in search.retrieve("beta alpha", 1, "default")] == ["first"]
    assert search.retrieve("beta", namespace="missing") == []
    assert search.retrieve("alpha", top_k=0) == []

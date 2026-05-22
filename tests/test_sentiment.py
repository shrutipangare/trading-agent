"""Tests for the FinBERT production service."""
from src.models.finbert import get_finbert


def test_singleton():
    assert get_finbert() is get_finbert()


def test_analyze_positive():
    results = get_finbert().analyze(["Apple reports record revenue and profit growth"])
    assert results[0].score > 0
    assert results[0].label == "positive"


def test_analyze_negative():
    results = get_finbert().analyze(["Company reports massive losses and files for bankruptcy"])
    assert results[0].score < 0
    assert results[0].label == "negative"


def test_batch():
    texts = ["Strong earnings beat", "Revenue declines sharply", "Company holds steady"]
    assert len(get_finbert().analyze(texts)) == 3


def test_aggregate_bullish():
    fb = get_finbert()
    results = fb.analyze(["Record profits", "Strong growth", "Beat estimates"])
    agg = fb.aggregate(results)
    assert agg["label"] == "bullish"
    assert agg["score"] > 0
    assert agg["sample_size"] == 3


def test_aggregate_empty():
    agg = get_finbert().aggregate([])
    assert agg["label"] == "neutral"
    assert agg["score"] == 0.0


def test_device_loaded():
    fb = get_finbert()
    fb.load()
    assert fb.is_loaded
    assert fb.device_name in ("cpu", "cuda", "mps")

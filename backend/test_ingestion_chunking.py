from ingestion import _simple_chunk, _chunk_with_overlap


def test_simple_chunk_splits_text():
    text = "a" * 100
    chunks = _simple_chunk(text, max_chars=30)
    assert len(chunks) >= 4
    assert "".join(chunks) == text


def test_chunk_with_overlap_reconstructs_text():
    text = "a" * 500
    chunks = _chunk_with_overlap(text, max_chars=100, overlap=20)
    assert len(chunks) >= 2
    assert chunks[0] == text[:100]
    assert sum(len(c) for c in chunks) >= len(text)


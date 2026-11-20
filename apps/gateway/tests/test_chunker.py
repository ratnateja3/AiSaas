from apps.gateway.providers.chunker import TTSClauseChunker


def test_chunker_strong_punctuation():
    chunker = TTSClauseChunker(min_chars_strong=5)
    # Hindi/Telugu sentences with . ? !
    tokens = ["నమస్కారం!", " మీకు", " ఎలా", " సహాయపడగలను?"]
    result = []
    for t in tokens:
        result.extend(chunker.process_token(t))
    result.extend(chunker.flush())

    assert len(result) == 2
    assert result[0] == "నమస్కారం!"
    assert result[1] == "మీకు ఎలా సహాయపడగలను?"


def test_chunker_indic_danda():
    chunker = TTSClauseChunker(min_chars_strong=5)
    # Hindi sentence with danda । and double danda ॥
    tokens = ["नमस्ते, ", "आप ", "कैसे ", "हैं। ", "मैं ", "आपकी ", "सहायता ", "करूँगा॥"]
    result = []
    for t in tokens:
        result.extend(chunker.process_token(t))
    result.extend(chunker.flush())

    assert len(result) == 2
    assert "हैं।" in result[0]
    assert "करूँगा॥" in result[1]


def test_chunker_avoids_tiny_fragments_on_comma():
    chunker = TTSClauseChunker(min_chars_weak=20)
    # "హలో," is only 5 chars, should not split immediately on comma
    clauses1 = chunker.process_token("హలో,")
    assert clauses1 == []

    # Continuing text makes buffer long enough
    clauses2 = chunker.process_token(" నేను మీ బ్యాంక్ అసిస్టెంట్‌ని,")
    assert len(clauses2) == 1
    assert clauses2[0] == "హలో, నేను మీ బ్యాంక్ అసిస్టెంట్‌ని,"


def test_chunker_preserves_decimal_numbers():
    chunker = TTSClauseChunker(min_chars_strong=5)
    tokens = ["మీ ", "ఖాతా ", "వడ్డీ ", "రేటు ", "7.5%", " ఉంది."]
    result = []
    for t in tokens:
        result.extend(chunker.process_token(t))
    result.extend(chunker.flush())

    assert len(result) == 1
    assert "7.5%" in result[0]
    assert result[0] == "మీ ఖాతా వడ్డీ రేటు 7.5% ఉంది."


def test_chunker_fallback_on_long_sentence():
    chunker = TTSClauseChunker(min_chars_weak=15, max_chars_fallback=40)
    tokens = ["ఇది ఒక చాలా పొడవైన వాక్యం ఎటువంటి విరామ చిహ్నాలు లేకుండా నిరంతరం కొనసాగుతుంది"]
    result = []
    for t in tokens:
        result.extend(chunker.process_token(t))
    result.extend(chunker.flush())

    # Should have split into at least 2 clauses even without punctuation
    assert len(result) >= 2


def test_chunk_stream_generator():
    chunker = TTSClauseChunker(min_chars_strong=5)
    tokens = ["నమస్కారం! ", "ఇది ", "రెండవ ", "వాక్యం."]
    clauses = []
    for t in tokens:
        clauses.extend(chunker.process_token(t))
    clauses.extend(chunker.flush())

    assert len(clauses) == 2
    assert clauses[0] == "నమస్కారం!"
    assert clauses[1] == "ఇది రెండవ వాక్యం."

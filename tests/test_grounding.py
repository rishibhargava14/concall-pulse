from app.summarize.chunking import chunk_text
from app.summarize.grounding import SourceIndex
from app.summarize.service import _dedupe, _verify

SRC = (
    "Revenue for the quarter was Rs. 1,200 crore, up 12% year on year. "
    "Commodity costs remain a concern but margins of around 18% are sustainable. "
    "Priya Shah: can you comment on input costs?"
)


def test_quote_must_be_verbatim():
    idx = SourceIndex(SRC)
    assert idx.quote_ok("Revenue for the quarter was Rs. 1,200 crore, up 12% year on year")
    assert idx.quote_ok("revenue for the quarter was rs 1200 crore up 12 year on year")   # formatting differences are fine
    assert not idx.quote_ok("Revenue grew strongly this quarter on the back of volumes")  # paraphrase
    assert not idx.quote_ok("up 12%")                                                      # too short to count as evidence


def test_numbers_must_exist_in_source():
    idx = SourceIndex(SRC)
    assert idx.numbers_ok("Rs. 1,200 crore", "12% growth")
    assert not idx.numbers_ok("Rs. 1,500 crore")
    assert not idx.numbers_ok("margins improved 250 bps")


def test_verify_drops_ungrounded_and_blanks_unknown_speaker():
    idx = SourceIndex(SRC)
    good = {"metric": "Revenue", "value": "Rs. 1,200 crore", "context": "up 12% YoY",
            "evidence": "Revenue for the quarter was Rs. 1,200 crore, up 12% year on year", "importance": 5}
    assert _verify("key_metrics", good, idx)["value"] == "Rs. 1,200 crore"
    assert _verify("key_metrics", {**good, "value": "Rs. 1,900 crore"}, idx) is None
    assert _verify("key_metrics", {**good, "evidence": "made up quote that is not present anywhere"}, idx) is None

    qa = {"question": "Input costs?", "answer": "Margins of around 18% are sustainable",
          "asked_by": "Priya Shah", "evidence": "margins of around 18% are sustainable", "importance": 4}
    assert _verify("notable_qa", qa, idx)["asked_by"] == "Priya Shah"
    assert _verify("notable_qa", {**qa, "asked_by": "John Smith"}, idx)["asked_by"] is None


def test_dedupe_keeps_highest_importance_and_caps():
    items = [
        {"text": "Management expects double digit volume growth in H2", "importance": 3},
        {"text": "Management expects double-digit volume growth in the second half", "importance": 5},
        {"text": "Capex guided at Rs. 300 crore", "importance": 2},
    ]
    out = _dedupe("guidance", items)
    assert len(out) == 2 and out[0]["importance"] == 5


def test_chunking_overlaps_and_covers_everything():
    paras = [f"Speaker {i}: " + ("word " * 40).strip() for i in range(30)]
    text = "\n\n".join(paras)
    chunks = chunk_text(text, max_chars=1500, overlap=450)
    assert len(chunks) > 1
    assert all(len(c) <= 1500 + 300 for c in chunks)
    joined = "\n\n".join(chunks)
    assert all(p in joined for p in paras)
    # consecutive chunks share some trailing/leading paragraphs
    assert set(chunks[0].split("\n\n")) & set(chunks[1].split("\n\n"))
    assert chunk_text("short", 1500, 100) == ["short"]

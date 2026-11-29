import pytest

from app.extract.clean import assemble, block_to_paragraph
from app.extract.pdf import ExtractionError, extract_pdf
from app.extract.transcript import (
    count_speaker_turns, infer_call_date, infer_quarter, looks_like_transcript, quarter_from_call_date,
)
from datetime import date


def test_extract_removes_header_footer_and_page_numbers(transcript_pdf):
    doc = extract_pdf(transcript_pdf)
    assert doc.pages == 4 and not doc.ocr_used
    assert "Earnings Call Transcript" not in doc.text          # running header gone
    assert "Page 1" not in doc.text and "Page 3" not in doc.text
    assert "Rs. 1,200 crore" in doc.text                         # content intact
    assert "\nModerator:" in "\n" + doc.text                      # speaker labels start paragraphs


def test_speaker_detection(transcript_pdf):
    text = extract_pdf(transcript_pdf).text
    assert count_speaker_turns(text) >= 8
    assert looks_like_transcript(text)
    assert not looks_like_transcript("Dear Sirs, please find attached the schedule of the analyst meet. " * 30)


def test_not_a_pdf():
    with pytest.raises(ExtractionError):
        extract_pdf(b"<html>blocked</html>")


def test_dehyphenation_and_paragraph_repair():
    assert block_to_paragraph("the manage-\nment said\ngrowth") == "the management said growth"
    text = assemble([["Moderator: first part of a sentence that"], ["continues on the next page."]])
    assert text == "Moderator: first part of a sentence that continues on the next page."


def test_quarter_inference():
    assert infer_quarter("Transcript of Q1 FY26 call") == "Q1 FY26"
    assert infer_quarter("", "results for Q3FY2025-26") == "Q3 FY26"
    assert infer_quarter("the second quarter of fiscal year 2026") == "Q2 FY26"
    assert infer_quarter("for the quarter ended June 30, 2025") == "Q1 FY26"
    assert infer_quarter("for the quarter ended March 31, 2025") == "Q4 FY25"
    assert infer_quarter("nothing here") is None
    assert quarter_from_call_date(date(2025, 7, 24)) == "Q1 FY26"
    assert quarter_from_call_date(date(2026, 1, 20)) == "Q3 FY26"
    assert quarter_from_call_date(date(2025, 5, 2)) == "Q4 FY25"


def test_call_date_skips_period_end_dates():
    text = "Results for the quarter ended June 30, 2025. Conference call on 24th July 2025."
    assert infer_call_date(text, today=date(2026, 1, 1)) == date(2025, 7, 24)
    assert infer_call_date("no dates", today=date(2026, 1, 1)) is None

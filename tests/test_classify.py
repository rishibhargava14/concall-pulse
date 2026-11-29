from app.ingest.classify import Kind, classify
from app.ingest.types import Announcement


def ann(subject="", details="", category="", urls=("https://x/y.pdf",)):
    return Announcement("NSE", "1", "TCS", "532540", "TCS", subject, details, category, tuple(urls), None)


def test_transcript_with_attachment():
    a = ann("Analysts/Institutional Investor Meet/Con. Call Updates", "Transcript of Q1 FY26 earnings call")
    assert classify(a) is Kind.TRANSCRIPT


def test_transcript_without_attachment_is_not_ingestible():
    assert classify(ann(details="Transcript of earnings call", urls=())) is not Kind.TRANSCRIPT


def test_audio_recording_only():
    a = ann("Analysts/Institutional Investor Meet/Con. Call Updates", "Audio recording of earnings conference call")
    assert classify(a) is Kind.AUDIO


def test_transcript_promised_later_is_audio_only():
    a = ann("Analysts/Institutional Investor Meet/Con. Call Updates", "Audio link; transcript will be uploaded within 5 working days")
    assert classify(a) is Kind.AUDIO


def test_intimation_and_presentation_ignored():
    assert classify(ann("Analysts/Institutional Investor Meet/Con. Call Updates", "Schedule of analyst meet")) is Kind.OTHER
    assert classify(ann("Investor Presentation", "Q1 results presentation")) is Kind.OTHER
    assert classify(ann("Outcome of Board Meeting", "Financial results")) is Kind.OTHER

import pymupdf
import pytest

SPEAKERS = [
    ("Moderator", "Ladies and gentlemen, good day and welcome to the Acme Ltd Q1 FY26 earnings conference call held on July 24, 2025."),
    ("Rahul Mehta", "Thank you. Revenue for the quarter was Rs. 1,200 crore, up 12% year on year, and EBITDA margin was 18.5%."),
    ("Rahul Mehta", "We expect double digit volume growth in the second half and we have guided capex of Rs. 300 crore for FY26."),
    ("Moderator", "We will now begin the question and answer session. Our first question is from Priya Shah of Alpha Securities."),
    ("Priya Shah", "Can you comment on input cost pressure and whether margins can hold at 18% going forward?"),
    ("Rahul Mehta", "Commodity costs remain a concern, but we believe margins of around 18% are sustainable given pricing actions."),
    ("Moderator", "Thank you. Our next question is from Amit Rao of Beta Capital."),
    ("Amit Rao", "How is the export business doing and what is the order book position?"),
    ("Rahul Mehta", "Exports grew 20% and the order book stands at Rs. 4,500 crore which gives us good visibility."),
    ("Moderator", "Thank you everyone. This concludes the conference call."),
]


def build_pdf(pages: int = 4) -> bytes:
    """A synthetic multi-page 'transcript' with running header, footer and page numbers."""
    doc = pymupdf.open()
    per_page = max(1, len(SPEAKERS) // pages + 1)
    for p in range(pages):
        page = doc.new_page()
        page.insert_text((72, 40), "Acme Ltd - Q1 FY26 Earnings Call Transcript", fontsize=9)
        page.insert_text((72, 820), f"Page {p + 1}", fontsize=9)
        y = 90
        for who, line in SPEAKERS[p * per_page : (p + 1) * per_page]:
            rect = pymupdf.Rect(72, y, 520, y + 70)
            page.insert_textbox(rect, f"{who}: {line}", fontsize=10)
            y += 80
    return doc.tobytes()


@pytest.fixture
def transcript_pdf() -> bytes:
    return build_pdf()

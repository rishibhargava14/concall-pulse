from __future__ import annotations

from ..models import Summary


def render_markdown(s: Summary) -> str:
    title = f"{s.company} ({s.nse_symbol})"
    meta = [m for m in (s.quarter, s.call_date and f"call on {s.call_date}") if m]
    out = [f"# {title}", ""]
    if meta:
        out += [" - ".join(meta), ""]
    if s.tone:
        out += [f"**Management tone:** {s.tone.label} ({s.tone.score:+.1f}). {s.tone.rationale}", ""]

    def bullets(heading: str, lines: list[str]) -> None:
        if lines:
            out.extend([f"## {heading}", "", *(f"- {line}" for line in lines), ""])

    bullets("TL;DR", s.tldr)
    bullets("Management commentary", [i.text for i in s.management_commentary])
    bullets("Guidance and outlook", [i.text for i in s.guidance])
    bullets("Segment performance", [f"**{x.segment}:** {x.notes}" for x in s.segment_performance])

    if s.key_metrics:
        out += ["## Key numbers", "", "| Metric | Value | Context |", "|---|---|---|"]
        out += [f"| {_cell(m.metric)} | {_cell(m.value)} | {_cell(m.context)} |" for m in s.key_metrics]
        out.append("")

    if s.notable_qa:
        out += ["## Notable Q&A", ""]
        for qa in s.notable_qa:
            who = f" ({qa.asked_by})" if qa.asked_by else ""
            out += [f"**Q{who}:** {qa.question}", "", f"**A:** {qa.answer}", ""]

    bullets("Risks and concerns", [i.text for i in s.risks])

    sources = ", ".join(f"[{r.exchange}]({r.url})" for r in s.sources) or f"[{s.source}]({s.source_url})"
    q = s.quality
    note = f"{q.facts_kept} facts kept, {q.facts_dropped} dropped by the grounding check"
    if q.partial:
        note += "; partial summary (some steps failed)"
    out += ["---", f"Source: {sources}. {q.pages} pages, model `{q.model}`. {note}.", ""]
    return "\n".join(out)


def _cell(text: str) -> str:
    return text.replace("|", "/").replace("\n", " ")

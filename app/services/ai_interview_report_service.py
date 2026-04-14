"""
AI Interview Report Generation Service

Generates downloadable reports (PDF, Excel, JSON) for completed AI interviews.
Two report types:
  - Coverage Report: per-skill state-transition trail, cluster coverage, timeline
  - Evaluation Report: formula-based scoring, section breakdown, recommendation

Reports are generated on-demand and cached in MinIO/S3 for subsequent downloads.
"""
import io
import json
import logging
from datetime import datetime
from typing import Optional
from xml.sax.saxutils import escape as xml_escape

from reportlab.lib import colors
from reportlab.lib.pagesizes import letter
from reportlab.lib.styles import getSampleStyleSheet, ParagraphStyle
from reportlab.lib.units import inch
from reportlab.platypus import (
    SimpleDocTemplate, Table, TableStyle, Paragraph, Spacer, PageBreak,
)
from reportlab.lib.enums import TA_LEFT, TA_CENTER, TA_RIGHT
from reportlab.pdfbase.pdfmetrics import stringWidth

from openpyxl import Workbook
from openpyxl.styles import Font, PatternFill, Alignment, Border, Side

logger = logging.getLogger(__name__)

# ── Color palette ──────────────────────────────────────────────────────────────
_GREEN = "#22c55e"
_YELLOW = "#eab308"
_ORANGE = "#f97316"
_RED = "#ef4444"
_GRAY = "#9ca3af"
_DARK = "#1f2937"
_LIGHT_BG = "#f9fafb"

_LEVEL_COLORS = {
    "covered": _GREEN,
    "medium": _YELLOW,
    "low": _ORANGE,
    "skipped": _RED,
    "not_started": _GRAY,
}

_BAND_COLORS = {
    "STRONG_YES": _GREEN,
    "YES": "#3b82f6",
    "MAYBE": _YELLOW,
    "NO": _RED,
}


# =============================================================================
# PDF Generation
# =============================================================================

def _build_styles():
    """Build custom paragraph styles for report PDFs."""
    styles = getSampleStyleSheet()
    styles.add(ParagraphStyle(
        "ReportTitle", parent=styles["Title"],
        fontSize=20, spaceAfter=12, textColor=colors.HexColor(_DARK),
    ))
    styles.add(ParagraphStyle(
        "SectionHeader", parent=styles["Heading2"],
        fontSize=14, spaceBefore=16, spaceAfter=8,
        textColor=colors.HexColor(_DARK),
    ))
    styles.add(ParagraphStyle(
        "SubHeader", parent=styles["Heading3"],
        fontSize=11, spaceBefore=10, spaceAfter=4,
        textColor=colors.HexColor("#374151"),
    ))
    styles.add(ParagraphStyle(
        "BodySmall", parent=styles["Normal"],
        fontSize=9, leading=12, textColor=colors.HexColor("#4b5563"),
    ))
    styles.add(ParagraphStyle(
        "Formula", parent=styles["Normal"],
        fontSize=9, leading=12, fontName="Courier",
        textColor=colors.HexColor("#6366f1"), backColor=colors.HexColor("#f5f3ff"),
        borderPadding=4,
    ))
    return styles


def _header_footer(canvas_obj, doc, title: str, candidate: str, date_str: str):
    """Draw header/footer on each page."""
    canvas_obj.saveState()
    # Header
    canvas_obj.setFont("Helvetica-Bold", 9)
    canvas_obj.setFillColor(colors.HexColor(_DARK))
    canvas_obj.drawString(doc.leftMargin, doc.height + doc.topMargin + 10, title)
    canvas_obj.setFont("Helvetica", 8)
    canvas_obj.setFillColor(colors.HexColor(_GRAY))
    canvas_obj.drawRightString(
        doc.width + doc.leftMargin, doc.height + doc.topMargin + 10,
        f"{candidate} | {date_str}",
    )
    # Footer
    canvas_obj.setFont("Helvetica", 7)
    canvas_obj.drawString(doc.leftMargin, 0.5 * inch, f"Page {doc.page}")
    canvas_obj.drawRightString(
        doc.width + doc.leftMargin, 0.5 * inch,
        f"Generated {datetime.utcnow().strftime('%Y-%m-%d %H:%M UTC')}",
    )
    canvas_obj.restoreState()


def _candidate_info_table(interview: dict, styles) -> Table:
    """Build the candidate info header table."""
    data = [
        [
            Paragraph(f"<b>Candidate:</b> {xml_escape(interview.get('candidate_name') or 'N/A')}", styles["BodySmall"]),
            Paragraph(f"<b>Position:</b> {xml_escape(interview.get('position') or interview.get('jd_title') or 'N/A')}", styles["BodySmall"]),
        ],
        [
            Paragraph(f"<b>Date:</b> {interview.get('completed_at', '')[:10] if interview.get('completed_at') else 'N/A'}", styles["BodySmall"]),
            Paragraph(f"<b>Duration:</b> {interview.get('ai_evaluation', {}).get('duration_minutes', 'N/A')} min", styles["BodySmall"]),
        ],
    ]
    t = Table(data, colWidths=[3.2 * inch, 3.2 * inch])
    t.setStyle(TableStyle([
        ("BACKGROUND", (0, 0), (-1, -1), colors.HexColor(_LIGHT_BG)),
        ("TEXTCOLOR", (0, 0), (-1, -1), colors.HexColor(_DARK)),
        ("VALIGN", (0, 0), (-1, -1), "MIDDLE"),
        ("TOPPADDING", (0, 0), (-1, -1), 6),
        ("BOTTOMPADDING", (0, 0), (-1, -1), 6),
        ("LEFTPADDING", (0, 0), (-1, -1), 10),
        ("BOX", (0, 0), (-1, -1), 0.5, colors.HexColor("#e5e7eb")),
    ]))
    return t


# ── Coverage Report PDF ───────────────────────────────────────────────────────

def generate_coverage_pdf(interview: dict) -> bytes:
    """Generate a Skill Coverage Report PDF from interview data."""
    buf = io.BytesIO()
    styles = _build_styles()
    ai_eval = interview.get("ai_evaluation") or {}
    candidate = interview.get("candidate_name") or "Candidate"
    date_str = (interview.get("completed_at") or "")[:10]

    doc = SimpleDocTemplate(buf, pagesize=letter, topMargin=0.9 * inch, bottomMargin=0.8 * inch)
    elements = []

    # Title
    elements.append(Paragraph("Skill Coverage Report", styles["ReportTitle"]))
    elements.append(_candidate_info_table(interview, styles))
    elements.append(Spacer(1, 12))

    # Coverage summary
    scm = ai_eval.get("skill_coverage_map") or {}
    total = len(scm)
    covered = sum(1 for v in scm.values() if v in ("covered", "medium"))
    low = sum(1 for v in scm.values() if v == "low")
    skipped = sum(1 for v in scm.values() if v in ("skipped", "not_started"))

    summary_data = [[
        Paragraph(f"<b>Total Skills:</b> {total}", styles["BodySmall"]),
        Paragraph(f"<b>Covered:</b> {covered}", styles["BodySmall"]),
        Paragraph(f"<b>Low:</b> {low}", styles["BodySmall"]),
        Paragraph(f"<b>Not Assessed:</b> {skipped}", styles["BodySmall"]),
    ]]
    t = Table(summary_data, colWidths=[1.6 * inch] * 4)
    t.setStyle(TableStyle([
        ("BACKGROUND", (0, 0), (-1, -1), colors.HexColor("#f0fdf4")),
        ("BOX", (0, 0), (-1, -1), 0.5, colors.HexColor(_GREEN)),
        ("TOPPADDING", (0, 0), (-1, -1), 8),
        ("BOTTOMPADDING", (0, 0), (-1, -1), 8),
        ("LEFTPADDING", (0, 0), (-1, -1), 8),
    ]))
    elements.append(t)
    elements.append(Spacer(1, 16))

    # Coverage trail per skill
    trail = ai_eval.get("coverage_trail") or {}
    if trail:
        elements.append(Paragraph("Skill Coverage Trail", styles["SectionHeader"]))
        for skill, transitions in trail.items():
            if not transitions:
                continue
            priority = (ai_eval.get("skill_priority_map") or {}).get(skill, "must_have")
            priority_label = "Must Have" if priority == "must_have" else "Nice to Have"
            final = (ai_eval.get("skill_coverage_map") or {}).get(skill, "not_started")
            color = _LEVEL_COLORS.get(final, _GRAY)

            elements.append(Paragraph(
                f"<b>{xml_escape(skill)}</b> &nbsp; "
                f"<font color='{color}'>[{final.replace('_', ' ').title()}]</font> &nbsp; "
                f"<font color='{_GRAY}' size='8'>{priority_label}</font>",
                styles["SubHeader"],
            ))

            trail_rows = [["", "Q#", "State", "Score", "Follow-up"]]
            for i, entry in enumerate(transitions):
                marker = ">" if i == len(transitions) - 1 else "|"
                trail_rows.append([
                    marker,
                    str(entry.get("q_num", "")),
                    entry.get("state", "").replace("_", " ").title(),
                    str(entry.get("score", "-")) if entry.get("score") is not None else "-",
                    "Yes" if entry.get("is_follow_up") else "",
                ])
            tt = Table(trail_rows, colWidths=[0.3 * inch, 0.5 * inch, 1.5 * inch, 0.8 * inch, 0.8 * inch])
            tt.setStyle(TableStyle([
                ("FONTSIZE", (0, 0), (-1, -1), 8),
                ("TEXTCOLOR", (0, 0), (-1, 0), colors.HexColor(_GRAY)),
                ("FONTNAME", (0, 0), (-1, 0), "Helvetica-Bold"),
                ("LINEBELOW", (0, 0), (-1, 0), 0.5, colors.HexColor("#e5e7eb")),
                ("VALIGN", (0, 0), (-1, -1), "TOP"),
                ("TOPPADDING", (0, 0), (-1, -1), 2),
                ("BOTTOMPADDING", (0, 0), (-1, -1), 2),
            ]))
            elements.append(tt)
            elements.append(Spacer(1, 8))
    else:
        elements.append(Paragraph("No coverage trail data available.", styles["BodySmall"]))

    # Question timeline — prefer grouped (main + follow-ups) if available, else flat
    q_groups = ai_eval.get("question_groups") or []
    qh = ai_eval.get("question_history") or []
    if q_groups:
        elements.append(PageBreak())
        elements.append(Paragraph("Question Timeline", styles["SectionHeader"]))
        q_rows = [["Q#", "Skill", "Round", "Type", "Score"]]
        for g in q_groups:
            q_rows.append([
                f"Q{g.get('q_num', '')}",
                xml_escape(g.get("skill", "") or ""),
                (g.get("round_type") or "").replace("_", " ").title()[:20],
                g.get("response_type", ""),
                str(g.get("score", "-")) if g.get("score") is not None else "-",
            ])
            for fu in (g.get("follow_ups") or []):
                q_rows.append([
                    f"  └ Q{fu.get('q_num', '')}",
                    f"  {xml_escape(fu.get('question_intent', 'follow-up'))}",
                    "",
                    fu.get("response_type", ""),
                    str(fu.get("score", "-")) if fu.get("score") is not None else "-",
                ])
        qt = Table(q_rows, colWidths=[0.7 * inch, 2.0 * inch, 1.3 * inch, 1.0 * inch, 0.6 * inch])
        qt.setStyle(TableStyle([
            ("FONTSIZE", (0, 0), (-1, -1), 8),
            ("FONTNAME", (0, 0), (-1, 0), "Helvetica-Bold"),
            ("BACKGROUND", (0, 0), (-1, 0), colors.HexColor("#f3f4f6")),
            ("LINEBELOW", (0, 0), (-1, 0), 0.5, colors.HexColor("#d1d5db")),
            ("ROWBACKGROUNDS", (0, 1), (-1, -1), [colors.white, colors.HexColor(_LIGHT_BG)]),
            ("VALIGN", (0, 0), (-1, -1), "TOP"),
            ("TOPPADDING", (0, 0), (-1, -1), 3),
            ("BOTTOMPADDING", (0, 0), (-1, -1), 3),
        ]))
        elements.append(qt)
    elif qh:
        # Fallback: flat question timeline for v1 data (no question_groups).
        elements.append(PageBreak())
        elements.append(Paragraph("Question Timeline", styles["SectionHeader"]))
        q_rows = [["Q#", "Skill", "Round", "Type", "Score"]]
        for q in qh:
            q_rows.append([
                str(q.get("question_number", "")),
                xml_escape(q.get("topic", "") or ""),
                q.get("round_type", "").replace("_", " ").title()[:20],
                q.get("response_type", ""),
                str(q.get("score", "-")) if q.get("score") is not None else "-",
            ])
        qt = Table(q_rows, colWidths=[0.5 * inch, 2.0 * inch, 1.5 * inch, 1.0 * inch, 0.6 * inch])
        qt.setStyle(TableStyle([
            ("FONTSIZE", (0, 0), (-1, -1), 8),
            ("FONTNAME", (0, 0), (-1, 0), "Helvetica-Bold"),
            ("BACKGROUND", (0, 0), (-1, 0), colors.HexColor("#f3f4f6")),
            ("LINEBELOW", (0, 0), (-1, 0), 0.5, colors.HexColor("#d1d5db")),
            ("ROWBACKGROUNDS", (0, 1), (-1, -1), [colors.white, colors.HexColor(_LIGHT_BG)]),
            ("VALIGN", (0, 0), (-1, -1), "TOP"),
            ("TOPPADDING", (0, 0), (-1, -1), 3),
            ("BOTTOMPADDING", (0, 0), (-1, -1), 3),
        ]))
        elements.append(qt)

    doc.build(
        elements,
        onFirstPage=lambda c, d: _header_footer(c, d, "Skill Coverage Report", candidate, date_str),
        onLaterPages=lambda c, d: _header_footer(c, d, "Skill Coverage Report", candidate, date_str),
    )
    return buf.getvalue()


# ── Evaluation Report PDF ─────────────────────────────────────────────────────

def generate_evaluation_pdf(interview: dict) -> bytes:
    """Generate an Evaluation Report PDF with formula transparency."""
    buf = io.BytesIO()
    styles = _build_styles()
    ai_eval = interview.get("ai_evaluation") or {}
    candidate = interview.get("candidate_name") or "Candidate"
    date_str = (interview.get("completed_at") or "")[:10]

    doc = SimpleDocTemplate(buf, pagesize=letter, topMargin=0.9 * inch, bottomMargin=0.8 * inch)
    elements = []

    # Title
    elements.append(Paragraph("Evaluation Report", styles["ReportTitle"]))
    elements.append(_candidate_info_table(interview, styles))
    elements.append(Spacer(1, 12))

    # Overall score + recommendation
    formula = ai_eval.get("scoring_formula") or {}
    overall = formula.get("overall_score", ai_eval.get("capability_score", 0) or 0)
    if overall and overall <= 10:
        overall = overall * 10
    recommendation = formula.get("recommendation", "N/A")
    band_color = _BAND_COLORS.get(recommendation, _GRAY)

    elements.append(Paragraph(
        f"<b>Overall Score: {round(overall, 1)} / 100</b> &nbsp;&nbsp; "
        f"<font color='{band_color}'><b>{recommendation.replace('_', ' ')}</b></font>",
        styles["SectionHeader"],
    ))
    if formula.get("formula_text"):
        elements.append(Paragraph(formula["formula_text"], styles["Formula"]))
    elements.append(Spacer(1, 12))

    # Section scores
    sections = formula.get("sections") or []
    if sections:
        elements.append(Paragraph("Section Breakdown", styles["SectionHeader"]))
        sec_rows = [["Section", "Score", "Weight", "Contribution"]]
        for s in sections:
            sec_rows.append([
                s.get("name", ""),
                f"{s.get('score', 0):.1f}",
                f"{s.get('weight', 0)}%",
                f"{s.get('contribution', 0):.1f}",
            ])
        st = Table(sec_rows, colWidths=[2.5 * inch, 1.0 * inch, 1.0 * inch, 1.2 * inch])
        st.setStyle(TableStyle([
            ("FONTSIZE", (0, 0), (-1, -1), 9),
            ("FONTNAME", (0, 0), (-1, 0), "Helvetica-Bold"),
            ("BACKGROUND", (0, 0), (-1, 0), colors.HexColor("#eff6ff")),
            ("LINEBELOW", (0, 0), (-1, 0), 0.5, colors.HexColor("#93c5fd")),
            ("ALIGN", (1, 0), (-1, -1), "CENTER"),
            ("TOPPADDING", (0, 0), (-1, -1), 5),
            ("BOTTOMPADDING", (0, 0), (-1, -1), 5),
        ]))
        elements.append(st)
        elements.append(Spacer(1, 12))

    # Per-skill score cards
    cards = ai_eval.get("skill_score_cards") or []
    if cards:
        elements.append(Paragraph("Per-Skill Score Cards", styles["SectionHeader"]))
        card_rows = [["Skill", "Cluster", "Priority", "Base", "Modifiers", "Final", "%"]]
        for c in cards:
            mods = c.get("modifiers", {})
            mod_parts = []
            if mods.get("follow_up_bonus"):
                mod_parts.append(f"+{mods['follow_up_bonus']}")
            if mods.get("depth_bonus"):
                mod_parts.append(f"+{mods['depth_bonus']}")
            if mods.get("idk_penalty"):
                mod_parts.append(str(mods["idk_penalty"]))
            mod_str = ", ".join(mod_parts) if mod_parts else "-"

            card_rows.append([
                xml_escape(c.get("skill", "")),
                xml_escape(c.get("cluster", "") or "")[:20],
                "MH" if c.get("priority") == "must_have" else "NH",
                f"{c.get('base_score', 0):.1f}",
                mod_str,
                f"{c.get('final_score', 0):.1f}",
                f"{c.get('final_pct', 0):.0f}%",
            ])
        ct = Table(card_rows, colWidths=[1.5 * inch, 1.0 * inch, 0.5 * inch, 0.6 * inch, 0.8 * inch, 0.6 * inch, 0.6 * inch])
        ct.setStyle(TableStyle([
            ("FONTSIZE", (0, 0), (-1, -1), 8),
            ("FONTNAME", (0, 0), (-1, 0), "Helvetica-Bold"),
            ("BACKGROUND", (0, 0), (-1, 0), colors.HexColor("#f3f4f6")),
            ("LINEBELOW", (0, 0), (-1, 0), 0.5, colors.HexColor("#d1d5db")),
            ("ROWBACKGROUNDS", (0, 1), (-1, -1), [colors.white, colors.HexColor(_LIGHT_BG)]),
            ("ALIGN", (3, 0), (-1, -1), "CENTER"),
            ("TOPPADDING", (0, 0), (-1, -1), 3),
            ("BOTTOMPADDING", (0, 0), (-1, -1), 3),
        ]))
        elements.append(ct)
        elements.append(Spacer(1, 12))

    # Strengths & Weaknesses
    strengths = ai_eval.get("strengths") or []
    weaknesses = ai_eval.get("weaknesses") or []
    if strengths or weaknesses:
        elements.append(Paragraph("Strengths & Areas for Improvement", styles["SectionHeader"]))
        if strengths:
            for s in strengths[:5]:
                elements.append(Paragraph(f"+ {xml_escape(str(s))}", styles["BodySmall"]))
        if weaknesses:
            elements.append(Spacer(1, 6))
            for w in weaknesses[:5]:
                elements.append(Paragraph(f"- {xml_escape(str(w))}", styles["BodySmall"]))
        elements.append(Spacer(1, 8))

    # Summary / narrative
    summary = ai_eval.get("narrative_insight") or ai_eval.get("candidate_summary") or ""
    if summary:
        elements.append(Paragraph("Summary", styles["SectionHeader"]))
        elements.append(Paragraph(xml_escape(str(summary)[:2000]), styles["BodySmall"]))

    doc.build(
        elements,
        onFirstPage=lambda c, d: _header_footer(c, d, "Evaluation Report", candidate, date_str),
        onLaterPages=lambda c, d: _header_footer(c, d, "Evaluation Report", candidate, date_str),
    )
    return buf.getvalue()


# =============================================================================
# Excel Generation
# =============================================================================

_HEADER_FILL = PatternFill(start_color="1F2937", end_color="1F2937", fill_type="solid")
_HEADER_FONT = Font(color="FFFFFF", bold=True, size=10)
_BODY_FONT = Font(size=9)
_THIN_BORDER = Border(
    bottom=Side(style="thin", color="E5E7EB"),
)


def _auto_width(ws):
    """Auto-size columns based on content."""
    for col in ws.columns:
        max_len = 0
        col_letter = col[0].column_letter
        for cell in col:
            val = str(cell.value or "")
            max_len = max(max_len, len(val))
        ws.column_dimensions[col_letter].width = min(max_len + 4, 40)


def generate_coverage_excel(interview: dict) -> bytes:
    """Generate a Skill Coverage Report as Excel workbook."""
    ai_eval = interview.get("ai_evaluation") or {}
    wb = Workbook()

    # Sheet 1: Summary
    ws = wb.active
    ws.title = "Summary"
    scm = ai_eval.get("skill_coverage_map") or {}
    ws.append(["Skill Coverage Summary"])
    ws.append(["Candidate", interview.get("candidate_name", "N/A")])
    ws.append(["Position", interview.get("position") or interview.get("jd_title") or "N/A"])
    ws.append(["Date", (interview.get("completed_at") or "")[:10]])
    ws.append(["Total Skills", len(scm)])
    ws.append(["Covered (Medium+)", sum(1 for v in scm.values() if v in ("covered", "medium"))])
    ws.append(["Low", sum(1 for v in scm.values() if v == "low")])
    ws.append(["Not Assessed", sum(1 for v in scm.values() if v in ("skipped", "not_started"))])
    _auto_width(ws)

    # Sheet 2: Coverage Trail
    ws2 = wb.create_sheet("Coverage Trail")
    headers = ["Skill", "Priority", "Final Level", "Q#", "State", "Score", "Follow-Up"]
    ws2.append(headers)
    for cell in ws2[1]:
        cell.fill = _HEADER_FILL
        cell.font = _HEADER_FONT
    trail = ai_eval.get("coverage_trail") or {}
    spm = ai_eval.get("skill_priority_map") or {}
    for skill, transitions in trail.items():
        for entry in transitions:
            ws2.append([
                skill,
                spm.get(skill, "must_have"),
                scm.get(skill, "not_started"),
                entry.get("q_num", ""),
                entry.get("state", ""),
                entry.get("score", ""),
                "Yes" if entry.get("is_follow_up") else "",
            ])
    _auto_width(ws2)

    # Sheet 3: Question History
    ws3 = wb.create_sheet("Questions")
    q_headers = ["Q#", "Skill", "Round Type", "Response Type", "Score", "Timestamp"]
    ws3.append(q_headers)
    for cell in ws3[1]:
        cell.fill = _HEADER_FILL
        cell.font = _HEADER_FONT
    for qh in (ai_eval.get("question_history") or []):
        ws3.append([
            qh.get("question_number", ""),
            qh.get("topic", ""),
            qh.get("round_type", ""),
            qh.get("response_type", ""),
            qh.get("score", ""),
            qh.get("timestamp", ""),
        ])
    _auto_width(ws3)

    buf = io.BytesIO()
    wb.save(buf)
    return buf.getvalue()


def generate_evaluation_excel(interview: dict) -> bytes:
    """Generate an Evaluation Report as Excel workbook."""
    ai_eval = interview.get("ai_evaluation") or {}
    wb = Workbook()

    # Sheet 1: Summary
    ws = wb.active
    ws.title = "Summary"
    formula = ai_eval.get("scoring_formula") or {}
    ws.append(["Evaluation Report"])
    ws.append(["Candidate", interview.get("candidate_name", "N/A")])
    ws.append(["Position", interview.get("position") or interview.get("jd_title") or "N/A"])
    ws.append(["Date", (interview.get("completed_at") or "")[:10]])
    ws.append(["Overall Score", formula.get("overall_score", "")])
    ws.append(["Recommendation", formula.get("recommendation", "")])
    ws.append(["Formula", formula.get("formula_text", "")])
    ws.append([])
    # Sections
    ws.append(["Section", "Score", "Weight %", "Contribution"])
    for cell in ws[ws.max_row]:
        cell.font = Font(bold=True)
    for s in (formula.get("sections") or []):
        ws.append([s.get("name", ""), s.get("score", 0), s.get("weight", 0), s.get("contribution", 0)])
    _auto_width(ws)

    # Sheet 2: Skill Score Cards
    ws2 = wb.create_sheet("Skill Scores")
    headers = ["Skill", "Cluster", "Priority", "Base Score", "Follow-Up Bonus", "Depth Bonus", "IDK Penalty", "Final Score", "Final %", "Formula"]
    ws2.append(headers)
    for cell in ws2[1]:
        cell.fill = _HEADER_FILL
        cell.font = _HEADER_FONT
    for c in (ai_eval.get("skill_score_cards") or []):
        mods = c.get("modifiers", {})
        ws2.append([
            c.get("skill", ""),
            c.get("cluster", ""),
            c.get("priority", ""),
            c.get("base_score", 0),
            mods.get("follow_up_bonus", 0),
            mods.get("depth_bonus", 0),
            mods.get("idk_penalty", 0),
            c.get("final_score", 0),
            c.get("final_pct", 0),
            c.get("formula", ""),
        ])
    _auto_width(ws2)

    # Sheet 3: Strengths & Weaknesses
    ws3 = wb.create_sheet("Strengths & Weaknesses")
    ws3.append(["Type", "Description"])
    for cell in ws3[1]:
        cell.font = Font(bold=True)
    for s in (ai_eval.get("strengths") or []):
        ws3.append(["Strength", str(s)])
    for w in (ai_eval.get("weaknesses") or []):
        ws3.append(["Weakness", str(w)])
    _auto_width(ws3)

    buf = io.BytesIO()
    wb.save(buf)
    return buf.getvalue()


# =============================================================================
# JSON Generation
# =============================================================================

def generate_coverage_json(interview: dict) -> bytes:
    """Generate a Skill Coverage Report as JSON."""
    ai_eval = interview.get("ai_evaluation") or {}
    report = {
        "report_type": "coverage",
        "generated_at": datetime.utcnow().isoformat(),
        "candidate": interview.get("candidate_name"),
        "position": interview.get("position") or interview.get("jd_title"),
        "completed_at": interview.get("completed_at"),
        "skill_coverage_map": ai_eval.get("skill_coverage_map"),
        "skill_priority_map": ai_eval.get("skill_priority_map"),
        "coverage_trail": ai_eval.get("coverage_trail"),
        "question_history": ai_eval.get("question_history"),
        "total_questions": ai_eval.get("total_questions"),
        "duration_minutes": ai_eval.get("duration_minutes"),
    }
    return json.dumps(report, indent=2, default=str).encode("utf-8")


def generate_evaluation_json(interview: dict) -> bytes:
    """Generate an Evaluation Report as JSON."""
    ai_eval = interview.get("ai_evaluation") or {}
    report = {
        "report_type": "evaluation",
        "generated_at": datetime.utcnow().isoformat(),
        "candidate": interview.get("candidate_name"),
        "position": interview.get("position") or interview.get("jd_title"),
        "completed_at": interview.get("completed_at"),
        "overall_score": (ai_eval.get("scoring_formula") or {}).get("overall_score"),
        "recommendation": (ai_eval.get("scoring_formula") or {}).get("recommendation"),
        "scoring_formula": ai_eval.get("scoring_formula"),
        "skill_score_cards": ai_eval.get("skill_score_cards"),
        "section_scores": ai_eval.get("section_scores"),
        "cluster_insights": ai_eval.get("cluster_insights"),
        "capability_score": ai_eval.get("capability_score"),
        "strengths": ai_eval.get("strengths"),
        "weaknesses": ai_eval.get("weaknesses"),
        "narrative_insight": ai_eval.get("narrative_insight"),
        "total_questions": ai_eval.get("total_questions"),
        "duration_minutes": ai_eval.get("duration_minutes"),
    }
    return json.dumps(report, indent=2, default=str).encode("utf-8")


# =============================================================================
# Main Service
# =============================================================================

_GENERATORS = {
    ("coverage", "pdf"): generate_coverage_pdf,
    ("coverage", "excel"): generate_coverage_excel,
    ("coverage", "json"): generate_coverage_json,
    ("evaluation", "pdf"): generate_evaluation_pdf,
    ("evaluation", "excel"): generate_evaluation_excel,
    ("evaluation", "json"): generate_evaluation_json,
}

_CONTENT_TYPES = {
    "pdf": "application/pdf",
    "excel": "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
    "json": "application/json",
}

_EXTENSIONS = {
    "pdf": "pdf",
    "excel": "xlsx",
    "json": "json",
}


class AIInterviewReportService:
    """Generates AI interview reports on the fly. No caching — reports are
    fast to generate (<2s) and always reflect the latest ai_evaluation data."""

    def __init__(self, minio_service=None):
        # minio_service kept in signature for backward compat but unused.
        pass

    def generate(self, interview: dict, report_type: str, fmt: str) -> bytes:
        """Generate a report."""
        gen = _GENERATORS.get((report_type, fmt))
        if not gen:
            raise ValueError(f"Unsupported report: type={report_type}, format={fmt}")
        return gen(interview)

    # Legacy — kept as alias so any old callers don't break.
    def get_or_generate(
        self,
        interview: dict,
        report_type: str,
        fmt: str,
        tenant_id: str = "",
        session_id: str = "",
    ) -> bytes:
        """Alias for generate() — MinIO caching removed."""
        return self.generate(interview, report_type, fmt)

    @staticmethod
    def content_type(fmt: str) -> str:
        return _CONTENT_TYPES.get(fmt, "application/octet-stream")

    @staticmethod
    def filename(candidate: str, report_type: str, fmt: str) -> str:
        """Build a clean download filename."""
        safe_name = "".join(c if c.isalnum() or c in " _-" else "" for c in (candidate or "Candidate")).strip()
        safe_name = safe_name.replace(" ", "_")[:50]
        ext = _EXTENSIONS.get(fmt, fmt)
        date_str = datetime.utcnow().strftime("%Y-%m-%d")
        label = "Coverage" if report_type == "coverage" else "Evaluation"
        return f"{date_str}_{safe_name}_{label}.{ext}"

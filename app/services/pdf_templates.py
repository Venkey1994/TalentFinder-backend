"""
Assessment PDF Report Template Service
AS-25: Template-driven, extensible PDF generation
"""
import json
from io import BytesIO
from datetime import datetime
from typing import Dict, List, Any, Optional
from reportlab.lib import colors
from reportlab.lib.pagesizes import A4
from reportlab.lib.styles import getSampleStyleSheet, ParagraphStyle
from reportlab.lib.units import inch
from reportlab.platypus import (
    SimpleDocTemplate, Paragraph, Spacer, Table, TableStyle,
    KeepTogether, HRFlowable, Flowable
)
from reportlab.lib.enums import TA_CENTER, TA_LEFT, TA_RIGHT


# ── Colors (blue-only palette) ────────────────────────────────────────────────
BLUE = colors.HexColor('#1e3a5f')
BLUE_LIGHT = colors.HexColor('#e8eef6')
BLUE_MED = colors.HexColor('#3b6fa0')
TEXT = colors.HexColor('#1a1a1a')
TEXT_SEC = colors.HexColor('#555555')
TEXT_MUT = colors.HexColor('#999999')
BG_GRAY = colors.HexColor('#f5f5f5')
BORDER = colors.HexColor('#d0d0d0')
WHITE = colors.HexColor('#ffffff')


class ScoreBar(Flowable):
    """Blue-only horizontal progress bar."""
    def __init__(self, width, height, score, max_score=100):
        Flowable.__init__(self)
        self.width = float(width)
        self.height = float(height)
        self.score = float(min(float(score or 0), float(max_score)))
        self.max_score = float(max_score)

    def draw(self):
        self.canv.setFillColor(colors.HexColor('#e0e0e0'))
        self.canv.roundRect(0, 0, self.width, self.height, self.height / 2, fill=1, stroke=0)
        fill_w = (self.score / self.max_score) * self.width if self.max_score > 0 else 0
        if fill_w > 0:
            self.canv.setFillColor(BLUE_MED)
            self.canv.roundRect(0, 0, max(fill_w, self.height), self.height, self.height / 2, fill=1, stroke=0)


def _f(val, default=0):
    """Safely convert any value to float."""
    try:
        return float(val or default)
    except (TypeError, ValueError):
        return float(default)


def _parse_feedback(raw):
    """Parse AI feedback — could be JSON string, dict, or plain text. Returns summary string."""
    if not raw:
        return ''
    if isinstance(raw, dict):
        return raw.get('summary', str(raw))
    s = str(raw).strip()
    if s.startswith('{'):
        try:
            obj = json.loads(s)
            return obj.get('summary', s)
        except (json.JSONDecodeError, TypeError):
            pass
    return s


def _format_recommendation(val):
    """Format raw enum values like strong_no, strong_yes into readable text."""
    if not val or val == 'N/A':
        return val or 'N/A'
    mapping = {
        'strong_no': 'Strong No',
        'no': 'No',
        'maybe': 'Maybe',
        'yes': 'Yes',
        'strong_yes': 'Strong Yes',
    }
    return mapping.get(str(val).lower().strip(), str(val))


class AssessmentPDFTemplate:
    """Clean, corporate PDF report generator. Blue-only, consistent typography."""

    def __init__(self, tenant_config: Optional[Dict] = None):
        self.tenant_config = tenant_config or {}
        self.styles = getSampleStyleSheet()
        self.pw = A4[0] - 1.4 * inch  # page content width
        self._init_styles()

    def _init_styles(self):
        s = self.styles
        self.s_body = ParagraphStyle('Body', parent=s['Normal'], fontSize=9, leading=12.5,
                                     textColor=TEXT, fontName='Helvetica')
        self.s_body_sm = ParagraphStyle('BodySm', parent=s['Normal'], fontSize=8, leading=11,
                                        textColor=TEXT_SEC, fontName='Helvetica')
        self.s_bold = ParagraphStyle('Bold', parent=s['Normal'], fontSize=9, leading=12.5,
                                     textColor=TEXT, fontName='Helvetica-Bold')
        self.s_heading = ParagraphStyle('Hdg', parent=s['Normal'], fontSize=10, leading=13,
                                        textColor=BLUE, fontName='Helvetica-Bold',
                                        spaceBefore=2, spaceAfter=2)
        self.s_label = ParagraphStyle('Lbl', parent=s['Normal'], fontSize=8.5, leading=11,
                                      textColor=TEXT_SEC, fontName='Helvetica')
        self.s_muted = ParagraphStyle('Mut', parent=s['Normal'], fontSize=7.5, leading=10,
                                      textColor=TEXT_MUT, fontName='Helvetica')
        self.s_center = ParagraphStyle('Ctr', parent=s['Normal'], fontSize=9, leading=12,
                                       textColor=TEXT, fontName='Helvetica', alignment=TA_CENTER)

    # ── Helpers ────────────────────────────────────────────────────────────────

    def _section_header(self, title):
        """Returns a blue underlined section header. Uses keepWithNext to prevent orphaning."""
        p = Paragraph(f"<b>{title}</b>", self.s_heading)
        p.keepWithNext = True
        hr = HRFlowable(width="100%", thickness=1.5, color=BLUE, spaceAfter=4, spaceBefore=1)
        hr.keepWithNext = True
        return [p, hr]

    def _kv_table(self, items, label_w=1.6*inch):
        """Key-value table with gray label column."""
        data = []
        for k, v in items:
            data.append([
                Paragraph(f"<b>{k}</b>", self.s_label),
                Paragraph(str(v), self.s_body),
            ])
        t = Table(data, colWidths=[label_w, self.pw - label_w])
        t.setStyle(TableStyle([
            ('VALIGN', (0, 0), (-1, -1), 'MIDDLE'),
            ('TOPPADDING', (0, 0), (-1, -1), 3),
            ('BOTTOMPADDING', (0, 0), (-1, -1), 3),
            ('LEFTPADDING', (0, 0), (-1, -1), 6),
            ('RIGHTPADDING', (0, 0), (-1, -1), 6),
            ('BACKGROUND', (0, 0), (0, -1), BG_GRAY),
            ('LINEBELOW', (0, 0), (-1, -1), 0.5, BORDER),
        ]))
        return t

    def _score_label(self, score):
        score = _f(score)
        if score >= 90: return 'Outstanding'
        if score >= 80: return 'Excellent'
        if score >= 70: return 'Good'
        if score >= 60: return 'Average'
        if score >= 50: return 'Below Average'
        return 'Needs Improvement'

    # ── Generate ───────────────────────────────────────────────────────────────

    def generate(self, data: Dict[str, Any]) -> bytes:
        buf = BytesIO()
        doc = SimpleDocTemplate(buf, pagesize=A4,
                                topMargin=0.5*inch, bottomMargin=0.55*inch,
                                leftMargin=0.7*inch, rightMargin=0.7*inch)
        el = []

        el.extend(self._header(data))
        el.append(Spacer(1, 4))
        el.extend(self._scores_summary(data))
        el.append(Spacer(1, 4))
        el.extend(self._candidate_info(data))
        el.append(Spacer(1, 4))
        el.extend(self._jd_info(data))
        el.append(Spacer(1, 4))
        el.extend(self._overview(data))
        el.append(Spacer(1, 4))

        if data.get('detailed_results'):
            el.extend(self._evaluations(data))

        el.append(Spacer(1, 4))
        el.extend(self._final_outcome(data))
        el.append(Spacer(1, 8))
        el.extend(self._footer(data))

        doc.build(el, onFirstPage=self._page_decor, onLaterPages=self._page_decor)
        b = buf.getvalue()
        buf.close()
        return b

    def _page_decor(self, canvas, doc):
        canvas.saveState()
        canvas.setFont('Helvetica', 7)
        canvas.setFillColor(TEXT_MUT)
        canvas.drawRightString(A4[0] - 0.7*inch, 0.35*inch, f"Page {canvas.getPageNumber()}")
        canvas.setStrokeColor(BORDER)
        canvas.setLineWidth(0.4)
        canvas.line(0.7*inch, 0.42*inch, A4[0] - 0.7*inch, 0.42*inch)
        canvas.restoreState()

    # ── Sections ───────────────────────────────────────────────────────────────

    def _header(self, data):
        title = data.get('assessment_title', 'Assessment')
        jd = data.get('jd_title', '')
        candidate = data.get('candidate', {})
        name = candidate.get('name', '')

        rows = [[Paragraph("<b>ASSESSMENT REPORT</b>", ParagraphStyle(
            'HdrTitle', parent=self.s_body, fontSize=14, textColor=WHITE,
            fontName='Helvetica-Bold', alignment=TA_CENTER, leading=18))]]
        if name:
            rows.append([Paragraph(name, ParagraphStyle(
                'HdrName', parent=self.s_body, fontSize=10, textColor=colors.HexColor('#c5d5e8'),
                alignment=TA_CENTER))])
        if jd:
            rows.append([Paragraph(f"{jd}  |  {title}", ParagraphStyle(
                'HdrSub', parent=self.s_body, fontSize=8.5, textColor=colors.HexColor('#a0b4cc'),
                alignment=TA_CENTER))])

        t = Table(rows, colWidths=[self.pw])
        t.setStyle(TableStyle([
            ('BACKGROUND', (0, 0), (-1, -1), BLUE),
            ('ALIGN', (0, 0), (-1, -1), 'CENTER'),
            ('TOPPADDING', (0, 0), (0, 0), 10),
            ('BOTTOMPADDING', (0, -1), (0, -1), 9),
            ('TOPPADDING', (0, 1), (0, -1), 1),
            ('BOTTOMPADDING', (0, 0), (0, 0), 2),
        ]))

        ts = data.get('generated_at', datetime.utcnow())
        if isinstance(ts, datetime):
            ts = ts.strftime('%B %d, %Y  %H:%M UTC')
        meta = Paragraph(f"Generated: {ts}", ParagraphStyle(
            'Meta', parent=self.s_muted, alignment=TA_RIGHT))

        return [t, Spacer(1, 3), meta]

    def _scores_summary(self, data):
        """Compact score row — blue only, no giant numbers."""
        stats = data.get('summary_stats', {})
        outcome = data.get('final_outcome', {})
        tech = _f(stats.get('technical_score'))
        code = _f(stats.get('coding_score'))
        passed = outcome.get('passed', False)

        cells = []
        widths = []
        for label, score in [('Technical', tech), ('Coding', code)]:
            if score <= 0:
                continue
            cell_content = [
                Paragraph(f"<b>{score:.0f}%</b>", ParagraphStyle(
                    'ScNum', parent=self.s_body, fontSize=18, fontName='Helvetica-Bold',
                    textColor=BLUE, alignment=TA_CENTER, leading=22)),
                Paragraph(label.upper(), ParagraphStyle(
                    'ScLbl', parent=self.s_label, alignment=TA_CENTER, fontSize=7.5)),
                Spacer(1, 2),
                Paragraph(self._score_label(score), ParagraphStyle(
                    'ScRat', parent=self.s_label, alignment=TA_CENTER, fontSize=7)),
            ]
            inner = Table([[c] for c in cell_content])
            inner.setStyle(TableStyle([
                ('ALIGN', (0, 0), (-1, -1), 'CENTER'),
                ('TOPPADDING', (0, 0), (-1, -1), 0),
                ('BOTTOMPADDING', (0, 0), (-1, -1), 0),
            ]))
            cells.append(inner)
            widths.append(self.pw * 0.3)

        # Result badge
        badge_text = "PASSED" if passed else "FAILED"
        badge = Table([[Paragraph(f"<b>{badge_text}</b>", ParagraphStyle(
            'Badge', parent=self.s_body, fontSize=11, fontName='Helvetica-Bold',
            textColor=BLUE, alignment=TA_CENTER))]])
        badge.setStyle(TableStyle([
            ('ALIGN', (0, 0), (-1, -1), 'CENTER'),
            ('VALIGN', (0, 0), (-1, -1), 'MIDDLE'),
            ('TOPPADDING', (0, 0), (-1, -1), 0),
            ('BOTTOMPADDING', (0, 0), (-1, -1), 0),
        ]))
        cells.append(badge)
        remaining = self.pw - sum(widths)
        widths.append(remaining)

        if not cells:
            return []

        t = Table([cells], colWidths=widths)
        t.setStyle(TableStyle([
            ('ALIGN', (0, 0), (-1, -1), 'CENTER'),
            ('VALIGN', (0, 0), (-1, -1), 'MIDDLE'),
            ('BOX', (0, 0), (-1, -1), 0.5, BORDER),
            ('LINEAFTER', (0, 0), (-2, -1), 0.5, BORDER),
            ('TOPPADDING', (0, 0), (-1, -1), 6),
            ('BOTTOMPADDING', (0, 0), (-1, -1), 6),
        ]))
        return [t]

    def _candidate_info(self, data):
        c = data.get('candidate', {})
        if not c:
            return []
        hdr = self._section_header("Candidate Information")
        left = [("Name", c.get('name', 'N/A')), ("Email", c.get('email', 'N/A')),
                ("Phone", c.get('phone', 'N/A'))]
        right = [("Invited", c.get('invited_at', 'N/A')), ("Started", c.get('started_at', 'N/A')),
                 ("Completed", c.get('completed_at', 'N/A')), ("Duration", c.get('time_taken', 'N/A'))]

        hw = self.pw / 2 - 2
        lt = self._kv_table(left, label_w=1*inch)
        rt = self._kv_table(right, label_w=1*inch)
        # Override column widths for side-by-side
        lt._colWidths = [1*inch, hw - 1*inch]
        rt._colWidths = [1*inch, hw - 1*inch]
        combined = Table([[lt, rt]], colWidths=[hw, hw])
        combined.setStyle(TableStyle([
            ('VALIGN', (0, 0), (-1, -1), 'TOP'),
            ('LEFTPADDING', (0, 0), (-1, -1), 0),
            ('RIGHTPADDING', (0, 0), (-1, -1), 0),
            ('TOPPADDING', (0, 0), (-1, -1), 0),
            ('BOTTOMPADDING', (0, 0), (-1, -1), 0),
        ]))
        return hdr + [combined]

    def _jd_info(self, data):
        jd = data.get('jd', {})
        if not jd:
            return []
        items = [(k, v) for k, v in [
            ("Title", jd.get('title')), ("Department", jd.get('department')),
            ("Location", jd.get('location')), ("Experience", jd.get('experience')),
        ] if v and v != 'N/A']
        if not items:
            return []
        hdr = self._section_header("Job Description")
        return hdr + [self._kv_table(items)]

    def _overview(self, data):
        ov = data.get('assessment_overview', {})
        items = [
            ("Total Sections", str(ov.get('total_sections', '-'))),
            ("Total Questions", str(ov.get('total_questions', '-'))),
            ("Duration", ov.get('total_duration', '-')),
            ("Passing Threshold", f"{ov.get('passing_threshold', 70)}%"),
            ("Proctoring", 'Enabled' if ov.get('proctoring_enabled') else 'Disabled'),
        ]
        hdr = self._section_header("Assessment Overview")
        return hdr + [self._kv_table(items)]

    def _build_question(self, qi, q):
        """Build flowable for a single question — kept together as one block."""
        pe = _f(q.get('points_earned'))
        pp = _f(q.get('points_possible'), 10)
        parts = []

        qt = q.get('question_text', 'N/A')
        parts.append(Paragraph(
            f"<b>Q{qi}.</b> {qt} <font color='#3b6fa0'>[{pe:.1f}/{pp:.1f}]</font>",
            self.s_bold))

        qtype = q.get('question_type', '')
        if qtype in ('mcq', 'single_choice'):
            ans = q.get('candidate_answer', '-')
            correct = q.get('correct_answer', '-')
            is_correct = q.get('is_correct', False)
            status = "Correct" if is_correct else "Incorrect"
            parts.append(Paragraph(f"<b>Answer:</b> {ans} ({status})", self.s_body))
            if not is_correct:
                parts.append(Paragraph(f"<b>Correct Answer:</b> {correct}", self.s_body))
        else:
            ans = q.get('candidate_answer', '-')
            display = str(ans)[:400] + ('...' if len(str(ans)) > 400 else '')
            parts.append(Paragraph(f"<b>Answer:</b> {display}", self.s_body))

        fb = _parse_feedback(q.get('ai_feedback'))
        if fb:
            parts.append(Paragraph(f"<i>Feedback: {fb}</i>", self.s_body_sm))

        parts.append(Spacer(1, 2))
        return KeepTogether(parts)

    def _evaluations(self, data):
        el = []
        # Main header — keepWithNext already set by _section_header
        el.extend(self._section_header("Detailed Evaluations"))

        for section in data.get('detailed_results', []):
            name = section.get('section_name', 'Section')
            score = _f(section.get('score'))

            # Section sub-header with keepWithNext — ensures it sticks to first question
            sec_text = f"<b>{name}</b>&nbsp;&nbsp;—&nbsp;&nbsp;{score:.1f}%&nbsp;&nbsp;—&nbsp;&nbsp;{self._score_label(score)}"
            sec_hdr = Paragraph(sec_text, ParagraphStyle(
                'SecH', parent=self.s_body, fontSize=9.5, fontName='Helvetica-Bold', textColor=BLUE))
            sec_hdr.keepWithNext = True
            sec_line = HRFlowable(width="100%", thickness=0.8, color=BLUE_MED, spaceAfter=3, spaceBefore=2)
            sec_line.keepWithNext = True

            el.append(sec_hdr)
            el.append(sec_line)

            # Each question as individual KeepTogether (small block, safe)
            questions = section.get('questions', [])
            for qi, q in enumerate(questions, 1):
                el.append(self._build_question(qi, q))

            el.append(Spacer(1, 3))

        return el

    def _final_outcome(self, data):
        outcome = data.get('final_outcome', {})
        passed = outcome.get('passed', False)
        threshold = _f(outcome.get('threshold'), 70)
        stats = data.get('summary_stats', {})

        status_text = "PASSED" if passed else "FAILED"

        # Score line
        parts = []
        for label, key in [("Technical", 'technical_score'), ("Coding", 'coding_score')]:
            v = _f(stats.get(key))
            if v > 0:
                parts.append(f"{label}: {v:.1f}%")
        parts.append(f"Threshold: {threshold:.0f}%")
        score_line = "  |  ".join(parts)

        hdr = self._section_header("Final Outcome")

        # Result row
        result_data = [
            [Paragraph("<b>Result</b>", self.s_label),
             Paragraph(f"<b>{status_text}</b>", ParagraphStyle(
                 'Res', parent=self.s_bold, fontSize=12, textColor=BLUE))],
            [Paragraph("<b>Scores</b>", self.s_label),
             Paragraph(score_line, self.s_body)],
        ]

        rec = _format_recommendation(outcome.get('recommendation'))
        if rec and rec != 'N/A':
            result_data.append([Paragraph("<b>Recommendation</b>", self.s_label),
                                Paragraph(rec, self.s_body)])

        reasoning = outcome.get('reasoning')
        if reasoning and reasoning != 'Score-based evaluation':
            result_data.append([Paragraph("<b>Reasoning</b>", self.s_label),
                                Paragraph(str(reasoning), self.s_body)])

        t = Table(result_data, colWidths=[1.6*inch, self.pw - 1.6*inch])
        t.setStyle(TableStyle([
            ('VALIGN', (0, 0), (-1, -1), 'TOP'),
            ('TOPPADDING', (0, 0), (-1, -1), 4),
            ('BOTTOMPADDING', (0, 0), (-1, -1), 4),
            ('LEFTPADDING', (0, 0), (-1, -1), 6),
            ('RIGHTPADDING', (0, 0), (-1, -1), 6),
            ('BACKGROUND', (0, 0), (0, -1), BG_GRAY),
            ('LINEBELOW', (0, 0), (-1, -1), 0.5, BORDER),
            ('BOX', (0, 0), (-1, -1), 0.5, BORDER),
        ]))

        return hdr + [t]

    def _footer(self, data):
        ft = self.tenant_config.get('footer_text',
            "This report is confidential. Unauthorized distribution is prohibited.")
        rid = data.get('report_id', '-')
        return [
            HRFlowable(width="100%", thickness=0.4, color=BORDER, spaceBefore=4, spaceAfter=4),
            Paragraph(ft, ParagraphStyle('Ft', parent=self.s_muted, alignment=TA_CENTER)),
            Paragraph(f"Report ID: {rid}  |  TalentFlow", ParagraphStyle(
                'FtId', parent=self.s_muted, alignment=TA_CENTER, fontSize=7)),
        ]

    # backward compat
    def _get_score_status(self, score):
        return self._score_label(score)

"""
Assessment PDF Report Template Service
AS-25: Template-driven, extensible PDF generation
"""
import json
import html
from io import BytesIO
from datetime import datetime
from app.utils.tz import tz_now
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


def _escape_text(val: Any) -> str:
    """Escape arbitrary text for safe use inside ReportLab paragraph markup."""
    if val is None:
        return ""
    return html.escape(str(val), quote=False)


def _escape_text_with_breaks(val: Any) -> str:
    """Escape text and preserve line breaks for code/log style blocks."""
    return _escape_text(val).replace("\r\n", "\n").replace("\r", "\n").replace("\n", "<br/>")


def _format_meta_timestamp(val: Any) -> str:
    """Format timestamps without hardcoding a timezone label."""
    if isinstance(val, datetime):
        tz_name = val.tzname() or ""
        base = val.strftime('%B %d, %Y  %H:%M')
        return f"{base} {tz_name}".strip()
    return str(val or "")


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
        p = Paragraph(f"<b>{_escape_text(title)}</b>", self.s_heading)
        p.keepWithNext = True
        hr = HRFlowable(width="100%", thickness=1.5, color=BLUE, spaceAfter=4, spaceBefore=1)
        hr.keepWithNext = True
        return [p, hr]

    def _kv_table(self, items, label_w=1.6*inch):
        """Key-value table with gray label column."""
        data = []
        for k, v in items:
            data.append([
                Paragraph(f"<b>{_escape_text(k)}</b>", self.s_label),
                Paragraph(_escape_text(v), self.s_body),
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

    def _score_label(self, score, threshold=70):
        score = _f(score)
        return 'Pass' if score >= _f(threshold, 70) else 'Fail'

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
        # Keep AI evaluation generation available in code for future use, but do not render it now.
        # el.extend(self._ai_evaluation(data))
        el.append(Spacer(1, 4))
        # Keep the Final Outcome builder in code for future use, but do not render it in the PDF now.
        # el.extend(self._final_outcome(data))
        el.append(Spacer(1, 8))
        # Keep footer rendering available in code for future use, but do not render it now.
        # el.extend(self._footer(data))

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
        assessment_id = data.get('assessment_id', '')
        candidate = data.get('candidate', {})
        candidate_id = candidate.get('id', '')

        rows = []
        rows.append([Paragraph("<b>ASSESSMENT REPORT</b>", ParagraphStyle(
            'HdrTitle', parent=self.s_body, fontSize=14, textColor=WHITE,
            fontName='Helvetica-Bold', alignment=TA_CENTER, leading=18))])
        if jd:
            rows.append([Paragraph(f"{_escape_text(jd)}  |  {_escape_text(title)}", ParagraphStyle(
                'HdrSub', parent=self.s_body, fontSize=8.5, textColor=colors.HexColor('#a0b4cc'),
                alignment=TA_CENTER))])
        if assessment_id:
            rows.append([Paragraph(f"Assessment ID: {_escape_text(assessment_id)}", ParagraphStyle(
                'HdrId', parent=self.s_body, fontSize=7, textColor=colors.HexColor('#8aa8c8'),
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

        # Meta line below banner: Generated timestamp + Tenant ID
        ts = data.get('generated_at', tz_now())
        meta_text = f"Generated: {_escape_text(_format_meta_timestamp(ts))}"
        if candidate_id:
            meta_text += f"  |  Candidate ID: {_escape_text(candidate_id)}"
        meta = Paragraph(meta_text, ParagraphStyle(
            'Meta', parent=self.s_muted, alignment=TA_RIGHT))

        return [t, Spacer(1, 3), meta]

    def _scores_summary(self, data):
        """Compact score row — blue only, no giant numbers. Shows all scores including 0%."""
        stats = data.get('summary_stats', {})
        outcome = data.get('final_outcome', {})
        threshold = _f(outcome.get('threshold'), 70)
        hr = _f(stats.get('hr_score'))
        tech = _f(stats.get('technical_score'))
        code = _f(stats.get('coding_score'))

        cells = []
        widths = []
        # Show all section scores (including 0%) — only skip if section didn't exist
        score_items = []
        if 'hr_score' in stats:
            score_items.append(('HR', hr))
        if 'technical_score' in stats:
            score_items.append(('Technical', tech))
        if 'coding_score' in stats:
            score_items.append(('Coding', code))
        # Calculate column width based on number of score items (reserve space for badge)
        score_col_width = self.pw * 0.22 if len(score_items) >= 3 else self.pw * 0.3
        for label, score in score_items:
            cell_content = [
                Paragraph(f"<b>{score:.0f}%</b>", ParagraphStyle(
                    'ScNum', parent=self.s_body, fontSize=18, fontName='Helvetica-Bold',
                    textColor=BLUE, alignment=TA_CENTER, leading=22)),
                Paragraph(label.upper(), ParagraphStyle(
                    'ScLbl', parent=self.s_label, alignment=TA_CENTER, fontSize=7.5)),
                Spacer(1, 2),
                Paragraph(self._score_label(score, threshold), ParagraphStyle(
                    'ScRat', parent=self.s_label, alignment=TA_CENTER, fontSize=7)),
            ]
            inner = Table([[c] for c in cell_content])
            inner.setStyle(TableStyle([
                ('ALIGN', (0, 0), (-1, -1), 'CENTER'),
                ('TOPPADDING', (0, 0), (-1, -1), 0),
                ('BOTTOMPADDING', (0, 0), (-1, -1), 0),
            ]))
            cells.append(inner)
            widths.append(score_col_width)

        # Keep the overall PASSED/FAILED badge logic in code for future use, but do not render it now.
        # badge_text = "PASSED" if passed else "FAILED"
        # badge = Table([[Paragraph(f"<b>{badge_text}</b>", ParagraphStyle(
        #     'Badge', parent=self.s_body, fontSize=11, fontName='Helvetica-Bold',
        #     textColor=BLUE, alignment=TA_CENTER))]])
        # badge.setStyle(TableStyle([
        #     ('ALIGN', (0, 0), (-1, -1), 'CENTER'),
        #     ('VALIGN', (0, 0), (-1, -1), 'MIDDLE'),
        #     ('TOPPADDING', (0, 0), (-1, -1), 0),
        #     ('BOTTOMPADDING', (0, 0), (-1, -1), 0),
        # ]))
        # cells.append(badge)

        if not cells:
            return []

        if widths and sum(widths) < self.pw:
            widths[-1] += self.pw - sum(widths)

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
            ("JD ID", jd.get('short_id')), ("Title", jd.get('title')),
            ("Department", jd.get('department')),
            ("Location", jd.get('location')), ("Experience", jd.get('experience')),
            ("JD Version", jd.get('version')),
        ] if v and v != 'N/A']
        if not items:
            return []
        hdr = self._section_header("Job Description")
        el = hdr + [self._kv_table(items)]

        # Description summary (truncate to ~300 chars for PDF)
        desc = jd.get('description', '')
        if desc:
            desc_text = str(desc).strip()
            if len(desc_text) > 300:
                desc_text = desc_text[:300] + '...'
            el.append(Spacer(1, 3))
            el.append(Paragraph(f"<b>Description:</b> {_escape_text(desc_text)}", self.s_body_sm))

        # Key Skills
        must_have = jd.get('must_have_skills', [])
        nice_to_have = jd.get('nice_to_have_skills', [])
        if must_have or nice_to_have:
            el.append(Spacer(1, 3))
            if must_have:
                skills_list = must_have if isinstance(must_have, list) else [must_have]
                el.append(Paragraph(f"<b>Must-Have Skills:</b> {_escape_text(', '.join(str(s) for s in skills_list))}", self.s_body_sm))
            if nice_to_have:
                skills_list = nice_to_have if isinstance(nice_to_have, list) else [nice_to_have]
                el.append(Paragraph(f"<b>Nice-to-Have Skills:</b> {_escape_text(', '.join(str(s) for s in skills_list))}", self.s_body_sm))

        return el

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
            f"<b>Q{qi}.</b> {_escape_text(qt)} <font color='#3b6fa0'>[{pe:.1f}/{pp:.1f}]</font>",
            self.s_bold))

        qtype = q.get('question_type', '')
        if qtype in ('mcq', 'single_choice'):
            ans = q.get('candidate_answer', '-')
            correct = q.get('correct_answer', '-')
            is_correct = q.get('is_correct', False)
            status = "Correct" if is_correct else "Incorrect"
            parts.append(Paragraph(f"<b>Answer:</b> {_escape_text(ans)} ({status})", self.s_body))
            if not is_correct:
                parts.append(Paragraph(f"<b>Correct Answer:</b> {_escape_text(correct)}", self.s_body))
        elif qtype == 'coding':
            code_lang = q.get('candidate_code_language') or 'unknown'
            code_answer = q.get('candidate_answer', '-') or '-'
            code_display = str(code_answer)[:1200] + ('...' if len(str(code_answer)) > 1200 else '')
            parts.append(Paragraph(f"<b>Language:</b> {_escape_text(code_lang)}", self.s_body))
            parts.append(Paragraph(f"<b>Code:</b> <br/><font name='Courier'>{_escape_text_with_breaks(code_display)}</font>", self.s_body))

            code_input = q.get('candidate_code_input')
            if code_input:
                input_display = str(code_input)[:500] + ('...' if len(str(code_input)) > 500 else '')
                parts.append(Paragraph(f"<b>Input:</b> <br/><font name='Courier'>{_escape_text_with_breaks(input_display)}</font>", self.s_body))

            exec_status = q.get('candidate_code_execution_status')
            if exec_status:
                parts.append(Paragraph(f"<b>Execution Status:</b> {_escape_text(str(exec_status).replace('_', ' '))}", self.s_body))

            candidate_output = q.get('candidate_code_execution_error') or q.get('candidate_code_execution_output')
            if candidate_output:
                output_display = str(candidate_output)[:800] + ('...' if len(str(candidate_output)) > 800 else '')
                parts.append(Paragraph(f"<b>Candidate Output:</b> <br/><font name='Courier'>{_escape_text_with_breaks(output_display)}</font>", self.s_body))

            # Keep execution-log rendering available in code for future use, but do not render it now.
            # exec_logs = q.get('candidate_code_execution_error') or q.get('candidate_code_execution_output')
            # if exec_logs:
            #     logs_display = str(exec_logs)[:800] + ('...' if len(str(exec_logs)) > 800 else '')
            #     parts.append(Paragraph(f"<b>Execution Logs:</b> <br/><font name='Courier'>{_escape_text_with_breaks(logs_display)}</font>", self.s_body))
        else:
            ans = q.get('candidate_answer', '-')
            display = str(ans)[:400] + ('...' if len(str(ans)) > 400 else '')
            parts.append(Paragraph(f"<b>Answer:</b> {_escape_text(display)}", self.s_body))

        fb = _parse_feedback(q.get('ai_feedback'))
        if fb:
            parts.append(Paragraph(f"<i>Feedback: {_escape_text(fb)}</i>", self.s_body_sm))

        parts.append(Spacer(1, 2))
        return KeepTogether(parts)

    def _evaluations(self, data):
        el = []
        # Main header — keepWithNext already set by _section_header
        el.extend(self._section_header("Detailed Evaluations"))

        for section in data.get('detailed_results', []):
            name = section.get('section_name', 'Section')
            score = _f(section.get('score'))
            threshold = _f(
                section.get('passing_threshold')
                or data.get('assessment_overview', {}).get('passing_threshold')
                or data.get('final_outcome', {}).get('threshold'),
                70,
            )

            # Section sub-header with keepWithNext — ensures it sticks to first question
            sec_text = f"<b>{name}</b>&nbsp;&nbsp;—&nbsp;&nbsp;{score:.1f}%&nbsp;&nbsp;—&nbsp;&nbsp;{self._score_label(score, threshold)}"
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

    def _ai_evaluation(self, data):
        """AI Evaluation section — summary, strengths, weaknesses, skill assessment."""
        ai = data.get('ai_evaluation', {})
        if not ai:
            return []

        summary = ai.get('summary', '')
        strengths = ai.get('strengths', [])
        weaknesses = ai.get('weaknesses', [])
        recommendation = ai.get('recommendation', '')
        reason = ai.get('recommendation_reason', '')
        skill_assessment = ai.get('skill_assessment', {})

        # Only show section if there's meaningful content
        if not summary and not strengths and not weaknesses and not reason:
            return []

        hdr = self._section_header("AI Evaluation")
        el = list(hdr)

        if summary:
            el.append(Paragraph(f"<b>Summary:</b> {_escape_text(summary)}", self.s_body))
            el.append(Spacer(1, 3))

        if strengths:
            items = strengths if isinstance(strengths, list) else [strengths]
            bullet_text = ''.join(f'<br/>&bull; {_escape_text(s)}' for s in items)
            el.append(Paragraph(f"<b>Strengths:</b>{bullet_text}", self.s_body))
            el.append(Spacer(1, 3))

        if weaknesses:
            items = weaknesses if isinstance(weaknesses, list) else [weaknesses]
            bullet_text = ''.join(f'<br/>&bull; {_escape_text(s)}' for s in items)
            el.append(Paragraph(f"<b>Areas for Improvement:</b>{bullet_text}", self.s_body))
            el.append(Spacer(1, 3))

        if skill_assessment and isinstance(skill_assessment, dict):
            skill_parts = [f"{_escape_text(k)}: {_escape_text(v)}" for k, v in skill_assessment.items()]
            el.append(Paragraph(f"<b>Skill Assessment:</b> {', '.join(skill_parts)}", self.s_body))
            el.append(Spacer(1, 3))

        if recommendation and recommendation != 'N/A':
            rec_text = _escape_text(_format_recommendation(recommendation))
            el.append(Paragraph(f"<b>Hiring Recommendation:</b> {rec_text}", self.s_body))
            if reason:
                el.append(Paragraph(f"<i>{_escape_text(reason)}</i>", self.s_body_sm))
            el.append(Spacer(1, 3))

        return el

    def _final_outcome(self, data):
        outcome = data.get('final_outcome', {})
        passed = outcome.get('passed', False)
        threshold = _f(outcome.get('threshold'), 70)
        stats = data.get('summary_stats', {})

        status_text = "PASSED" if passed else "FAILED"

        # Score line — show round scores (HR, Technical, Coding) and threshold; overall is omitted
        parts = []
        for label, key in [("HR", 'hr_score'), ("Technical", 'technical_score'), ("Coding", 'coding_score')]:
            if key in stats:
                v = _f(stats.get(key))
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
        tenant_name = data.get('tenant_name', '')
        result_ts = data.get('result_timestamp', '')

        el = [HRFlowable(width="100%", thickness=0.4, color=BORDER, spaceBefore=4, spaceAfter=4)]
        el.append(Paragraph(ft, ParagraphStyle('Ft', parent=self.s_muted, alignment=TA_CENTER)))

        # Footer meta line: tenant name, report ID, result timestamp
        meta_parts = []
        if tenant_name:
            meta_parts.append(tenant_name)
        meta_parts.append(f"Report ID: {rid}")
        if result_ts and result_ts != 'N/A':
            meta_parts.append(f"Evaluated: {result_ts}")
        meta_parts.append("TalentFlow")

        el.append(Paragraph("  |  ".join(meta_parts), ParagraphStyle(
            'FtId', parent=self.s_muted, alignment=TA_CENTER, fontSize=7)))
        return el

    # backward compat
    def _get_score_status(self, score):
        return self._score_label(score)

"""
PDF Scorecard Generation Service
Creates Screening Report matching the Figma design (2-page layout)
Optimised for readability on both desktop and mobile PDF viewers.
"""
from datetime import datetime
from typing import Dict, List, Optional
from xml.sax.saxutils import escape as xml_escape
from reportlab.lib import colors
from reportlab.lib.pagesizes import letter
from reportlab.lib.styles import getSampleStyleSheet, ParagraphStyle
from reportlab.lib.units import inch
from reportlab.platypus import (
    SimpleDocTemplate, Table, TableStyle, Paragraph, Spacer,
    Flowable, PageBreak
)
from reportlab.lib.enums import TA_LEFT, TA_CENTER, TA_RIGHT
from reportlab.pdfgen import canvas
from reportlab.pdfbase.pdfmetrics import stringWidth
from io import BytesIO


# =============================================================================
# Custom Flowables
# =============================================================================

class RoundedBadge(Flowable):
    """Draws text with a rounded pill-shaped background"""

    def __init__(self, text, text_color, bg_color, font_size=8, padding_x=8, padding_y=4):
        Flowable.__init__(self)
        self.text = text
        self.text_color = text_color
        self.bg_color = bg_color
        self.font_size = font_size
        self.padding_x = padding_x
        self.padding_y = padding_y
        self.text_width = stringWidth(text, 'Helvetica-Bold', font_size)
        self.width = self.text_width + (padding_x * 2)
        self.height = font_size + (padding_y * 2)

    def draw(self):
        self.canv.setFillColor(colors.HexColor(self.bg_color))
        radius = self.height / 2
        self.canv.roundRect(0, 0, self.width, self.height, radius, fill=1, stroke=0)
        self.canv.setFillColor(colors.HexColor(self.text_color))
        self.canv.setFont('Helvetica-Bold', self.font_size)
        self.canv.drawString(self.padding_x, self.padding_y + 1, self.text)


class CircleIcon(Flowable):
    """Draws a filled circle with centered text (for checkmark / AI icons)"""

    def __init__(self, bg_color, text, text_color="#ffffff", size=22):
        Flowable.__init__(self)
        self.bg_color = bg_color
        self.text = text
        self.text_color = text_color
        self.size = size
        self.width = size
        self.height = size

    def draw(self):
        r = self.size / 2
        self.canv.setFillColor(colors.HexColor(self.bg_color))
        self.canv.circle(r, r, r, fill=1, stroke=0)
        self.canv.setFillColor(colors.HexColor(self.text_color))
        self.canv.setFont('Helvetica-Bold', self.size * 0.5)
        self.canv.drawCentredString(r, r - self.size * 0.17, self.text)


class NumberedCanvas(canvas.Canvas):
    """Custom canvas for page numbers in footer"""

    def __init__(self, *args, **kwargs):
        canvas.Canvas.__init__(self, *args, **kwargs)
        self._saved_page_states = []

    def showPage(self):
        self._saved_page_states.append(dict(self.__dict__))
        self._startPage()

    def save(self):
        num_pages = len(self._saved_page_states)
        for state in self._saved_page_states:
            self.__dict__.update(state)
            self._draw_page_footer(num_pages)
            canvas.Canvas.showPage(self)
        canvas.Canvas.save(self)

    def _draw_page_footer(self, total_pages):
        self.saveState()
        # Gradient line above footer
        self.setStrokeColor(colors.HexColor('#3b82f6'))
        self.setLineWidth(2)
        self.line(50, 48, 562, 48)
        self.setStrokeColor(colors.HexColor('#f59e0b'))
        self.setLineWidth(1)
        self.line(50, 45.5, 562, 45.5)

        self.setFont('Helvetica', 8)
        self.setFillColor(colors.HexColor('#6b7280'))
        self.drawString(50, 32, "info@businessintegra.com")
        page_text = f"Page {self._pageNumber} of {total_pages}"
        self.drawCentredString(306, 32, page_text)
        self.drawRightString(562, 32, "301-474-9600")
        self.restoreState()


# =============================================================================
# PDF Scorecard Service
# =============================================================================

class PDFScorecardService:
    """Generates PDF scorecards matching the Figma design"""

    # Content width inside margins
    W = 6.8 * inch

    def __init__(self):
        pass

    @staticmethod
    def _esc(text):
        """Escape XML special characters for ReportLab Paragraph"""
        if not text:
            return text or ""
        return xml_escape(str(text))

    def _get_styles(self):
        base = getSampleStyleSheet()
        normal = base['Normal']
        # Wrapping style for table cells – ensures long text wraps cleanly
        wrap = ParagraphStyle('Wrap', parent=normal, fontSize=10, leading=14,
                              fontName='Helvetica', wordWrap='CJK')
        return {
            'base': base,
            'normal': normal,
            'wrap': wrap,
            'body': ParagraphStyle('Body', parent=normal, fontSize=10, leading=14,
                                   fontName='Helvetica', textColor=colors.HexColor('#000000'),
                                   wordWrap='CJK'),
            'small': ParagraphStyle('Small', parent=normal, fontSize=9, leading=12,
                                    fontName='Helvetica', textColor=colors.HexColor('#374151'),
                                    wordWrap='CJK'),
        }

    # -------------------------------------------------------------------------
    # Public API
    # -------------------------------------------------------------------------

    def generate_scorecard(
        self,
        candidate_name: str,
        job_title: str,
        job_id: str,
        overall_score: float,
        criteria_scores: Dict,
        score_breakdown: List[Dict],
        ai_summary: str,
        strengths: List[str],
        gaps: List[str],
        jd_version: int = 1,
        required_score: float = 65.0,
        preferred_score: float = 100.0,
        candidate_email: str = "",
        candidate_phone: str = "",
        candidate_title: str = "",
        candidate_company: str = "",
        candidate_location: str = "",
        candidate_experience_years: Optional[float] = None,
        jd_department: str = "",
        jd_location: str = "",
        jd_employment_type: str = "",
        jd_experience_range: str = "",
        jd_must_have_skills: str = "",
        jd_education: str = "",
        match_status: str = "",
        scoring_timestamp: Optional[str] = None,
        scored_by_name: str = "",
    ) -> bytes:

        styles = self._get_styles()
        W = self.W
        esc = self._esc

        buffer = BytesIO()
        doc = SimpleDocTemplate(
            buffer, pagesize=letter,
            rightMargin=50, leftMargin=50,
            topMargin=40, bottomMargin=55
        )

        story = []

        # ===================== PAGE 1 =====================

        # --- Header ---
        story.extend(self._page1_header(styles))

        # --- Blue Candidate Info Card (2×2) ---
        story.extend(self._candidate_card(
            esc(candidate_name), esc(job_title),
            esc(str(job_id)), jd_version, styles
        ))

        # --- Match Analysis ---
        story.extend(self._match_analysis(overall_score, required_score, preferred_score, styles))

        # --- Candidate & Job Information (2 cols × 4 rows) ---
        exp_str = f"{candidate_experience_years:.1f} years" if candidate_experience_years else "N/A"
        story.extend(self._candidate_job_info(
            esc(candidate_name), esc(candidate_email), esc(candidate_phone), exp_str,
            esc(job_title), esc(jd_employment_type), esc(jd_experience_range), esc(jd_education),
            styles
        ))

        # --- Screening Criteria Evaluation ---
        story.extend(self._criteria_section(score_breakdown, styles))

        # ===================== CONTINUED =====================
        story.append(Spacer(1, 0.2 * inch))

        # --- Hiring Recommendation ---
        story.extend(self._hiring_recommendation(
            esc(candidate_name), overall_score, esc(ai_summary), styles
        ))

        # --- AI-Powered Insights (Strengths & Gaps) ---
        story.extend(self._ai_insights(strengths, gaps, styles))

        # --- Scoring Metadata ---
        story.extend(self._scoring_metadata(esc(scoring_timestamp or ""), esc(scored_by_name), styles))

        doc.build(story, canvasmaker=NumberedCanvas)
        pdf_data = buffer.getvalue()
        buffer.close()
        return pdf_data

    # -------------------------------------------------------------------------
    # PAGE 1 Sections
    # -------------------------------------------------------------------------

    def _page1_header(self, styles):
        """Talentflow + Screening Report + Report Date"""
        elements = []
        W = self.W
        n = styles['base']['Normal']
        date_str = datetime.now().strftime("%d-%m-%Y")

        header_data = [[
            Paragraph("<font face='Helvetica-Bold' size=18 color='#2563eb'>Talentflow</font><br/>"
                       "<font face='Helvetica' size=10 color='#3b82f6'>Screening Report</font>", n),
            Paragraph(f"<font face='Helvetica' size=9 color='#6b7280'>Report Date</font><br/>"
                       f"<font face='Helvetica-Bold' size=12 color='#1e3a5f'>{date_str}</font>", n),
        ]]
        t = Table(header_data, colWidths=[W - 1.5 * inch, 1.5 * inch])
        t.setStyle(TableStyle([
            ('VALIGN', (0, 0), (-1, -1), 'TOP'),
            ('ALIGN', (1, 0), (1, 0), 'RIGHT'),
            ('BOTTOMPADDING', (0, 0), (-1, -1), 4),
        ]))
        elements.append(t)

        # Orange accent line
        line = Table([['']], colWidths=[W])
        line.setStyle(TableStyle([('LINEBELOW', (0, 0), (-1, -1), 3, colors.HexColor('#f59e0b'))]))
        elements.append(line)
        elements.append(Spacer(1, 0.12 * inch))
        return elements

    def _candidate_card(self, candidate_name, job_title, job_id, jd_version, styles):
        """Blue rounded card – 2 columns × 2 rows for mobile readability"""
        elements = []
        W = self.W
        n = styles['base']['Normal']

        lbl = '<font face="Helvetica-Bold" size=9 color="#2563eb">{}</font>'
        val = '<font face="Helvetica" size=10 color="#000000">{}</font>'
        cw = W / 2

        card_data = [
            [
                Paragraph(lbl.format("Candidate") + "<br/>" + val.format(candidate_name), n),
                Paragraph(lbl.format("Position") + "<br/>" + val.format(job_title), n),
            ],
            [
                Paragraph(lbl.format("Job Reference") + "<br/>" + val.format(f"{job_id} / v{jd_version}"), n),
                Paragraph(lbl.format("Report Type") + "<br/>" + val.format("Screening"), n),
            ],
        ]
        t = Table(card_data, colWidths=[cw, cw])
        t.setStyle(TableStyle([
            ('BACKGROUND', (0, 0), (-1, -1), colors.HexColor('#eff6ff')),
            ('BOX', (0, 0), (-1, -1), 1.5, colors.HexColor('#93c5fd')),
            ('ROUNDEDCORNERS', [6, 6, 6, 6]),
            ('VALIGN', (0, 0), (-1, -1), 'TOP'),
            ('TOPPADDING', (0, 0), (-1, -1), 10),
            ('BOTTOMPADDING', (0, 0), (-1, -1), 10),
            ('LEFTPADDING', (0, 0), (-1, -1), 12),
            ('RIGHTPADDING', (0, 0), (-1, -1), 12),
            ('INNERGRID', (0, 0), (-1, -1), 1, colors.HexColor('#bfdbfe')),
        ]))
        elements.append(t)
        elements.append(Spacer(1, 0.12 * inch))
        return elements

    def _match_analysis(self, overall, required, preferred, styles):
        """Match Analysis row: label + 3 score columns"""
        elements = []
        W = self.W
        n = styles['base']['Normal']

        def _score_cell(label, value):
            """Build a sub-table with label on top, large number below"""
            cell = Table(
                [
                    [Paragraph(f'<font face="Helvetica-Oblique" size=9 color="#2563eb">{label}</font>', n)],
                    [Paragraph(f'<font face="Helvetica-Bold" size=16 color="#1e3a5f">{value}</font>', n)],
                ],
                colWidths=[1.6 * inch]
            )
            cell.setStyle(TableStyle([
                ('ALIGN', (0, 0), (-1, -1), 'CENTER'),
                ('TOPPADDING', (0, 0), (-1, -1), 0),
                ('BOTTOMPADDING', (0, 0), (-1, -1), 0),
                ('LEFTPADDING', (0, 0), (-1, -1), 0),
                ('RIGHTPADDING', (0, 0), (-1, -1), 0),
            ]))
            return cell

        label_w = 1.4 * inch
        score_w = (W - label_w) / 3

        data = [[
            Paragraph('<font face="Helvetica-Bold" size=11 color="#1e3a5f">Match<br/>Analysis:</font>', n),
            _score_cell("Overall Match", f"{int(overall)}%"),
            _score_cell("Required Criteria", f"{int(required)}%"),
            _score_cell("Preferred Criteria", f"{int(preferred)}%"),
        ]]
        t = Table(data, colWidths=[label_w, score_w, score_w, score_w])
        t.setStyle(TableStyle([
            ('BACKGROUND', (0, 0), (-1, -1), colors.HexColor('#f8fafc')),
            ('BOX', (0, 0), (-1, -1), 1.5, colors.HexColor('#cbd5e1')),
            ('ROUNDEDCORNERS', [4, 4, 4, 4]),
            ('VALIGN', (0, 0), (-1, -1), 'MIDDLE'),
            ('ALIGN', (1, 0), (-1, -1), 'CENTER'),
            ('TOPPADDING', (0, 0), (-1, -1), 10),
            ('BOTTOMPADDING', (0, 0), (-1, -1), 10),
            ('LEFTPADDING', (0, 0), (-1, -1), 12),
            ('LINEBEFORE', (1, 0), (1, 0), 1, colors.HexColor('#cbd5e1')),
            ('LINEBEFORE', (2, 0), (2, 0), 1, colors.HexColor('#cbd5e1')),
            ('LINEBEFORE', (3, 0), (3, 0), 1, colors.HexColor('#cbd5e1')),
        ]))
        elements.append(t)
        elements.append(Spacer(1, 0.15 * inch))
        return elements

    def _candidate_job_info(self, name, email, phone, experience,
                            position, emp_type, exp_required, education, styles):
        """Candidate & Job Information – 3 cols × 3 rows for better readability"""
        elements = []
        W = self.W
        n = styles['base']['Normal']

        # Section header bar
        hdr = Table([[Paragraph(
            "<font face='Helvetica-Bold' size=11 color='#ffffff'>Candidate &amp; Job Information</font>", n
        )]], colWidths=[W])
        hdr.setStyle(TableStyle([
            ('BACKGROUND', (0, 0), (-1, -1), colors.HexColor('#1e3a5f')),
            ('ROUNDEDCORNERS', [6, 6, 0, 0]),
            ('TOPPADDING', (0, 0), (-1, -1), 8),
            ('BOTTOMPADDING', (0, 0), (-1, -1), 8),
            ('LEFTPADDING', (0, 0), (-1, -1), 12),
        ]))
        elements.append(hdr)

        lbl = '<font face="Helvetica-Bold" size=9 color="#6b7280">{}</font>'
        val = '<font face="Helvetica" size=10 color="#000000">{}</font>'
        cw = W / 3

        rows = [
            [
                Paragraph(lbl.format("Name") + "<br/>" + val.format(name or "N/A"), n),
                Paragraph(lbl.format("Email") + "<br/>" + val.format(email or "N/A"), n),
                Paragraph(lbl.format("Phone") + "<br/>" + val.format(phone or "N/A"), n),
            ],
            [
                Paragraph(lbl.format("Experience Required") + "<br/>" + val.format(exp_required or "N/A"), n),
                Paragraph(lbl.format("Position") + "<br/>" + val.format(position or "N/A"), n),
                Paragraph(lbl.format("Employment Type / Mode") + "<br/>" + val.format(emp_type or "N/A"), n),
            ],
        ]

        body = Table(rows, colWidths=[cw, cw, cw])
        body.setStyle(TableStyle([
            ('BACKGROUND', (0, 0), (-1, -1), colors.HexColor('#ffffff')),
            ('BOX', (0, 0), (-1, -1), 1.5, colors.HexColor('#cbd5e1')),
            ('INNERGRID', (0, 0), (-1, -1), 1, colors.HexColor('#e2e8f0')),
            ('VALIGN', (0, 0), (-1, -1), 'TOP'),
            ('TOPPADDING', (0, 0), (-1, -1), 8),
            ('BOTTOMPADDING', (0, 0), (-1, -1), 8),
            ('LEFTPADDING', (0, 0), (-1, -1), 12),
            ('RIGHTPADDING', (0, 0), (-1, -1), 8),
        ]))
        elements.append(body)
        elements.append(Spacer(1, 0.15 * inch))
        return elements

    def _criteria_section(self, score_breakdown, styles):
        """Screening Criteria Evaluation – 3 columns: Category | Score | Reasoning
        Header bar + column headers repeat on every page via repeatRows."""
        elements = []
        W = self.W
        n = styles['base']['Normal']
        esc = self._esc

        # 3 columns: Category (with badge) | Rating + Score | Reasoning
        cat_w = 1.6 * inch
        score_w = 1.1 * inch
        reason_w = W - cat_w - score_w

        # Row 0: Section header bar (spans all 3 columns)
        section_hdr = Paragraph(
            "<font face='Helvetica-Bold' size=11 color='#ffffff'>Screening Criteria Evaluation</font>", n
        )

        # Row 1: Column headers
        col_headers = [
            Paragraph("<font face='Helvetica-Bold' size=9 color='#1e3a5f'>Category</font>", n),
            Paragraph("<font face='Helvetica-Bold' size=9 color='#1e3a5f'>Score</font>", n),
            Paragraph("<font face='Helvetica-Bold' size=9 color='#1e3a5f'>Reasoning</font>", n),
        ]

        table_data = [
            [section_hdr, '', ''],   # row 0 – will be spanned
            col_headers,              # row 1
        ]

        wrap_style = ParagraphStyle('CriteriaWrap', parent=n, fontSize=9, leading=13,
                                    wordWrap='CJK')

        for item in score_breakdown:
            category = item.get('category', 'N/A')
            rating = item.get('rating', 0)
            score = item.get('score', 0)
            reasoning = item.get('reasoning', 'No reasoning provided')
            requirement = item.get('requirement', 'Required')

            if rating == 0 and score > 0:
                rating = min(10, round(score / 10))

            rating_label, rt_color, rt_bg = self._get_rating_colors(rating)

            # Requirement badge
            if requirement == "Required":
                req_tc, req_bg = "#dc2626", "#fee2e2"
            else:
                req_tc, req_bg = "#7c3aed", "#f3e8ff"

            cat_text = Paragraph(f"<font face='Helvetica-Bold' size=9>{esc(category)}</font>", n)
            req_badge = RoundedBadge(requirement, req_tc, req_bg, font_size=7, padding_x=5, padding_y=2)
            rating_badge = RoundedBadge(rating_label, rt_color, rt_bg, font_size=7, padding_x=5, padding_y=2)

            cat_cell = Table([[cat_text], [Spacer(1, 2)], [req_badge]], colWidths=[cat_w - 0.2 * inch])
            cat_cell.setStyle(TableStyle([
                ('VALIGN', (0, 0), (-1, -1), 'TOP'),
                ('TOPPADDING', (0, 0), (-1, -1), 0),
                ('BOTTOMPADDING', (0, 0), (-1, -1), 0),
                ('LEFTPADDING', (0, 0), (-1, -1), 0),
                ('RIGHTPADDING', (0, 0), (-1, -1), 0),
            ]))

            score_cell = Table([
                [Paragraph(f"<font face='Helvetica-Bold' size=10>{rating}/10</font>", n)],
                [Spacer(1, 2)],
                [rating_badge],
            ], colWidths=[score_w - 0.2 * inch])
            score_cell.setStyle(TableStyle([
                ('VALIGN', (0, 0), (-1, -1), 'TOP'),
                ('TOPPADDING', (0, 0), (-1, -1), 0),
                ('BOTTOMPADDING', (0, 0), (-1, -1), 0),
                ('LEFTPADDING', (0, 0), (-1, -1), 0),
                ('RIGHTPADDING', (0, 0), (-1, -1), 0),
            ]))

            table_data.append([
                cat_cell,
                score_cell,
                Paragraph(f'<font face="Helvetica" size=9 color="#374151">{esc(reasoning)}</font>',
                          wrap_style),
            ])

        # repeatRows=2 → row 0 (section header) + row 1 (column headers) repeat on every page
        criteria_table = Table(table_data, colWidths=[cat_w, score_w, reason_w], repeatRows=2)
        style_cmds = [
            # Row 0: dark section header spanning all columns
            ('SPAN', (0, 0), (-1, 0)),
            ('BACKGROUND', (0, 0), (-1, 0), colors.HexColor('#1e3a5f')),
            ('TOPPADDING', (0, 0), (-1, 0), 8),
            ('BOTTOMPADDING', (0, 0), (-1, 0), 8),
            ('LEFTPADDING', (0, 0), (-1, 0), 12),
            # Row 1: column headers
            ('BACKGROUND', (0, 1), (-1, 1), colors.HexColor('#dbeafe')),
            ('TOPPADDING', (0, 1), (-1, 1), 8),
            ('BOTTOMPADDING', (0, 1), (-1, 1), 8),
            # General styles
            ('BOX', (0, 0), (-1, -1), 1.5, colors.HexColor('#93c5fd')),
            ('INNERGRID', (0, 1), (-1, -1), 1, colors.HexColor('#e2e8f0')),
            ('VALIGN', (0, 0), (-1, -1), 'MIDDLE'),
            ('LEFTPADDING', (0, 1), (-1, -1), 8),
            ('RIGHTPADDING', (0, 1), (-1, -1), 8),
            ('TOPPADDING', (0, 2), (-1, -1), 6),
            ('BOTTOMPADDING', (0, 2), (-1, -1), 6),
        ]
        for i in range(2, len(table_data)):
            style_cmds.append(('BACKGROUND', (0, i), (-1, i), colors.white))
        criteria_table.setStyle(TableStyle(style_cmds))
        elements.append(criteria_table)
        return elements

    # -------------------------------------------------------------------------
    # PAGE 2 Sections
    # -------------------------------------------------------------------------

    def _page2_header(self, candidate_name, job_title, styles):
        """Mini header for page 2: Talentflow ... Candidate + Position (right)"""
        elements = []
        W = self.W
        n = styles['base']['Normal']

        right_style = ParagraphStyle('p2right', parent=n, alignment=TA_RIGHT)
        data = [[
            Paragraph("<font face='Helvetica-Bold' size=14 color='#2563eb'>Talentflow</font>", n),
            Paragraph(
                f"<font face='Helvetica-Bold' size=10 color='#1e3a5f'>{candidate_name}</font><br/>"
                f"<font face='Helvetica' size=9 color='#6b7280'>{job_title}</font>",
                right_style
            ),
        ]]
        t = Table(data, colWidths=[W - 2.5 * inch, 2.5 * inch])
        t.setStyle(TableStyle([
            ('VALIGN', (0, 0), (-1, -1), 'MIDDLE'),
            ('ALIGN', (1, 0), (1, 0), 'RIGHT'),
            ('BOTTOMPADDING', (0, 0), (-1, -1), 6),
        ]))
        elements.append(t)

        # Blue + orange accent line
        line = Table([['']], colWidths=[W])
        line.setStyle(TableStyle([('LINEBELOW', (0, 0), (-1, -1), 2, colors.HexColor('#3b82f6'))]))
        elements.append(line)
        elements.append(Spacer(1, 0.2 * inch))
        return elements

    def _hiring_recommendation(self, candidate_name, overall_score, ai_summary, styles):
        """Hiring Recommendation card with green left border"""
        elements = []
        W = self.W
        n = styles['base']['Normal']

        # Determine status
        if overall_score >= 50:
            status = "Eligible"
            status_color = "#16a34a"
            icon_bg = "#16a34a"
        else:
            status = "Not Eligible"
            status_color = "#dc2626"
            icon_bg = "#dc2626"

        # Icon + Title row
        icon = CircleIcon(icon_bg, "\u2713", "#ffffff", size=24)
        title_para = Paragraph(
            f"<font face='Helvetica-Bold' size=13 color='{status_color}'>Hiring Recommendation</font><br/>"
            f"<font face='Helvetica-Bold' size=10 color='{status_color}'>Status: {status}</font>",
            n
        )
        title_row = Table([[icon, title_para]], colWidths=[0.45 * inch, W - 0.85 * inch])
        title_row.setStyle(TableStyle([
            ('VALIGN', (0, 0), (-1, -1), 'MIDDLE'),
            ('LEFTPADDING', (0, 0), (-1, -1), 0),
            ('RIGHTPADDING', (0, 0), (-1, -1), 0),
        ]))

        # Recommendation text
        rec_text = (
            f"Based on comprehensive JD-based screening criteria, candidate "
            f"<b>{candidate_name}</b> has achieved an overall score of <b>{int(overall_score)}%</b>, "
        )
        if overall_score >= 50:
            rec_text += (
                "successfully meeting all required and preferred qualification thresholds. "
                "The candidate demonstrates strong alignment with the position requirements and is "
                "recommended to proceed to the next stage of the hiring process."
            )
        else:
            rec_text += (
                "which is below the required qualification thresholds. "
                "The candidate may need further evaluation or may not be suitable for this position at this time."
            )

        rec_para = Paragraph(
            f'<font face="Helvetica" size=10 color="#374151">{rec_text}</font>',
            ParagraphStyle('rec', parent=n, leading=15, wordWrap='CJK')
        )

        # Outer card with green left border
        inner = Table([[title_row], [Spacer(1, 4)], [rec_para]], colWidths=[W - 0.5 * inch])
        inner.setStyle(TableStyle([
            ('LEFTPADDING', (0, 0), (-1, -1), 0),
            ('RIGHTPADDING', (0, 0), (-1, -1), 0),
            ('TOPPADDING', (0, 0), (-1, -1), 2),
            ('BOTTOMPADDING', (0, 0), (-1, -1), 2),
        ]))

        card = Table([[inner]], colWidths=[W])
        card.setStyle(TableStyle([
            ('BACKGROUND', (0, 0), (-1, -1), colors.HexColor('#f0fdf4')),
            ('BOX', (0, 0), (-1, -1), 1.5, colors.HexColor('#86efac')),
            ('LINEBEFORE', (0, 0), (0, -1), 5, colors.HexColor('#16a34a')),
            ('ROUNDEDCORNERS', [6, 6, 6, 6]),
            ('TOPPADDING', (0, 0), (-1, -1), 14),
            ('BOTTOMPADDING', (0, 0), (-1, -1), 14),
            ('LEFTPADDING', (0, 0), (-1, -1), 16),
            ('RIGHTPADDING', (0, 0), (-1, -1), 14),
        ]))
        elements.append(card)
        elements.append(Spacer(1, 0.2 * inch))
        return elements

    def _ai_insights(self, strengths, gaps, styles):
        """Strengths & Weaknesses card with purple left border"""
        elements = []
        W = self.W
        n = styles['base']['Normal']
        esc = self._esc

        # Icon + Title row
        ai_badge = RoundedBadge("AI", "#ffffff", "#7c3aed", font_size=10, padding_x=8, padding_y=5)
        title_para = Paragraph(
            "<font face='Helvetica-Bold' size=13 color='#7c3aed'>Strengths &amp; Weaknesses</font>", n
        )
        title_row = Table([[ai_badge, title_para]], colWidths=[0.5 * inch, W - 0.95 * inch])
        title_row.setStyle(TableStyle([
            ('VALIGN', (0, 0), (-1, -1), 'MIDDLE'),
            ('LEFTPADDING', (0, 0), (-1, -1), 0),
        ]))

        # Strengths column
        s_header = '<font face="Helvetica-Bold" size=10 color="#16a34a">Strengths</font><br/><br/>'
        s_items = ""
        if strengths:
            for s in strengths:
                s_text = s if isinstance(s, str) else str(s)
                s_items += f'<font face="Helvetica" size=9 color="#374151">\u2713 &nbsp;{esc(s_text)}</font><br/>'
        else:
            s_items = '<font face="Helvetica" size=9 color="#9ca3af">No specific strengths identified</font>'

        # Weaknesses column
        g_header = '<font face="Helvetica-Bold" size=10 color="#dc2626">Weaknesses</font><br/><br/>'
        g_items = ""
        if gaps:
            for g in gaps:
                g_text = g if isinstance(g, str) else str(g)
                g_items += f'<font face="Helvetica" size=9 color="#374151">\u2717 &nbsp;{esc(g_text)}</font><br/>'
        else:
            g_items = '<font face="Helvetica" size=9 color="#9ca3af">No weaknesses identified</font>'

        col_w = (W - 0.6 * inch) / 2
        cols = Table([
            [
                Paragraph(s_header + s_items, ParagraphStyle('s', parent=n, leading=15, wordWrap='CJK')),
                Paragraph(g_header + g_items, ParagraphStyle('g', parent=n, leading=15, wordWrap='CJK')),
            ]
        ], colWidths=[col_w, col_w])
        cols.setStyle(TableStyle([
            ('VALIGN', (0, 0), (-1, -1), 'TOP'),
            ('LEFTPADDING', (0, 0), (-1, -1), 0),
            ('RIGHTPADDING', (0, 0), (-1, -1), 4),
        ]))

        # Outer card with purple left border
        inner = Table([[title_row], [Spacer(1, 6)], [cols]], colWidths=[W - 0.5 * inch])
        inner.setStyle(TableStyle([
            ('LEFTPADDING', (0, 0), (-1, -1), 0),
            ('RIGHTPADDING', (0, 0), (-1, -1), 0),
            ('TOPPADDING', (0, 0), (-1, -1), 2),
            ('BOTTOMPADDING', (0, 0), (-1, -1), 2),
        ]))

        card = Table([[inner]], colWidths=[W])
        card.setStyle(TableStyle([
            ('BACKGROUND', (0, 0), (-1, -1), colors.HexColor('#faf5ff')),
            ('BOX', (0, 0), (-1, -1), 1.5, colors.HexColor('#d8b4fe')),
            ('LINEBEFORE', (0, 0), (0, -1), 5, colors.HexColor('#7c3aed')),
            ('ROUNDEDCORNERS', [6, 6, 6, 6]),
            ('TOPPADDING', (0, 0), (-1, -1), 14),
            ('BOTTOMPADDING', (0, 0), (-1, -1), 14),
            ('LEFTPADDING', (0, 0), (-1, -1), 16),
            ('RIGHTPADDING', (0, 0), (-1, -1), 14),
        ]))
        elements.append(card)
        elements.append(Spacer(1, 0.25 * inch))
        return elements

    def _scoring_metadata(self, scoring_timestamp, scored_by_name, styles):
        """Scored On / Scored By box at bottom of page 2"""
        elements = []
        W = self.W
        n = styles['base']['Normal']

        if not scoring_timestamp and not scored_by_name:
            return elements

        lbl = '<font face="Helvetica" size=9 color="#6b7280">{}</font>'
        val = '<font face="Helvetica-Bold" size=11 color="#1e3a5f">{}</font>'

        data = [[
            Paragraph(lbl.format("Scored On") + "<br/>" + val.format(scoring_timestamp or "N/A"), n),
            Paragraph(lbl.format("Scored By") + "<br/>" + val.format(scored_by_name or "N/A"), n),
        ]]
        t = Table(data, colWidths=[W / 2, W / 2])
        t.setStyle(TableStyle([
            ('BOX', (0, 0), (-1, -1), 1.5, colors.HexColor('#cbd5e1')),
            ('LINEBEFORE', (1, 0), (1, 0), 1, colors.HexColor('#cbd5e1')),
            ('ROUNDEDCORNERS', [6, 6, 6, 6]),
            ('VALIGN', (0, 0), (-1, -1), 'TOP'),
            ('TOPPADDING', (0, 0), (-1, -1), 12),
            ('BOTTOMPADDING', (0, 0), (-1, -1), 12),
            ('LEFTPADDING', (0, 0), (-1, -1), 14),
            ('RIGHTPADDING', (0, 0), (-1, -1), 10),
        ]))
        elements.append(t)
        return elements

    # -------------------------------------------------------------------------
    # Helpers
    # -------------------------------------------------------------------------

    def _get_rating_colors(self, rating):
        """Return (label, text_color, bg_color) for rating badges
        Matches frontend DetailedScorecardTab.tsx getRatingRange logic exactly."""
        if rating >= 10:
            return "Excellent", "#15803d", "#dcfce7"
        elif rating >= 9:
            return "Very Good", "#15803d", "#dcfce7"
        elif rating >= 8:
            return "Good", "#111827", "#f3f4f6"
        elif rating >= 7:
            return "Average", "#b45309", "#fef3c7"
        else:
            return "Below Average", "#991b1b", "#fee2e2"


# Singleton instance
pdf_scorecard_service = PDFScorecardService()

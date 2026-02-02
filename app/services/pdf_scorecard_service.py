"""
PDF Scorecard Generation Service
Creates JD-Based Screening Report matching the HirePro format
"""
from datetime import datetime
from typing import Dict, List, Optional
from reportlab.lib import colors
from reportlab.lib.pagesizes import letter, A4
from reportlab.lib.styles import getSampleStyleSheet, ParagraphStyle
from reportlab.lib.units import inch
from reportlab.platypus import SimpleDocTemplate, Table, TableStyle, Paragraph, Spacer, Image, Flowable
from reportlab.lib.enums import TA_LEFT, TA_CENTER, TA_RIGHT, TA_JUSTIFY
from reportlab.pdfgen import canvas
from io import BytesIO


class RoundedBadge(Flowable):
    """A flowable that draws text with a rounded/pill-shaped background"""

    def __init__(self, text, text_color, bg_color, font_size=8, padding_x=8, padding_y=4):
        Flowable.__init__(self)
        self.text = text
        self.text_color = text_color
        self.bg_color = bg_color
        self.font_size = font_size
        self.padding_x = padding_x
        self.padding_y = padding_y

        # Calculate dimensions
        from reportlab.pdfbase.pdfmetrics import stringWidth
        self.text_width = stringWidth(text, 'Helvetica-Bold', font_size)
        self.width = self.text_width + (padding_x * 2)
        self.height = font_size + (padding_y * 2)

    def draw(self):
        """Draw the rounded badge"""
        # Draw rounded rectangle background
        self.canv.setFillColor(colors.HexColor(self.bg_color))
        self.canv.setStrokeColor(colors.HexColor(self.bg_color))

        # Draw pill shape (rounded rectangle with radius = height/2 for full oval ends)
        radius = self.height / 2
        self.canv.roundRect(0, 0, self.width, self.height, radius, fill=1, stroke=0)

        # Draw text centered
        self.canv.setFillColor(colors.HexColor(self.text_color))
        self.canv.setFont('Helvetica-Bold', self.font_size)
        text_x = self.padding_x
        text_y = self.padding_y + 1  # Small adjustment for vertical centering
        self.canv.drawString(text_x, text_y, self.text)


class NumberedCanvas(canvas.Canvas):
    """Custom canvas that tracks page numbers for footer"""

    def __init__(self, *args, **kwargs):
        canvas.Canvas.__init__(self, *args, **kwargs)
        self._saved_page_states = []

    def showPage(self):
        self._saved_page_states.append(dict(self.__dict__))
        self._startPage()

    def save(self):
        """Add page numbers to each page"""
        num_pages = len(self._saved_page_states)
        for state in self._saved_page_states:
            self.__dict__.update(state)
            self._draw_page_footer(num_pages)
            canvas.Canvas.showPage(self)
        canvas.Canvas.save(self)

    def _draw_page_footer(self, total_pages):
        """Draw footer with page X/Y format"""
        self.saveState()

        # Draw a line above footer
        self.setStrokeColor(colors.HexColor('#e2e8f0'))
        self.setLineWidth(0.5)
        self.line(50, 45, 562, 45)

        # Footer text
        self.setFont('Helvetica', 8)
        self.setFillColor(colors.HexColor('#374151'))

        # Email (left)
        self.drawString(50, 30, "Email: info@businessintegra.com")

        # Page number (center)
        page_text = f"Page: {self._pageNumber}/{total_pages}"
        self.drawCentredString(306, 30, page_text)

        # Phone (right)
        self.drawRightString(562, 30, "Phone: 301-474-9600")

        self.restoreState()


class PDFScorecardService:
    """Service to generate PDF scorecards in HirePro format"""

    def __init__(self):
        pass

    def _get_custom_styles(self):
        """Get custom paragraph styles - creates fresh each time"""
        styles = getSampleStyleSheet()

        # Define custom styles inline - using light blue and light gray
        custom_title = ParagraphStyle(
            name='PDFCustomTitle',
            parent=styles['Heading1'],
            fontSize=18,
            textColor=colors.HexColor('#64748b'),  # Light slate gray
            spaceAfter=10,
            alignment=TA_CENTER
        )

        section_header = ParagraphStyle(
            name='PDFSectionHeader',
            parent=styles['Heading2'],
            fontSize=11,
            textColor=colors.HexColor('#475569'),  # Slate gray
            spaceAfter=4,
            spaceBefore=10,
            fontName='Helvetica-Bold'
        )

        body_text = ParagraphStyle(
            name='PDFBodyText',
            parent=styles['Normal'],
            fontSize=9,
            leading=12,
            alignment=TA_JUSTIFY,
            textColor=colors.HexColor('#374151')  # Gray 700
        )

        small_text = ParagraphStyle(
            name='PDFSmallText',
            parent=styles['Normal'],
            fontSize=7,
            textColor=colors.HexColor('#9ca3af')  # Gray 400
        )

        return {
            'base': styles,
            'custom_title': custom_title,
            'section_header': section_header,
            'body_text': body_text,
            'small_text': small_text
        }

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
        required_score: float = 65.0,
        preferred_score: float = 100.0
    ) -> bytes:
        """
        Generate PDF scorecard matching HirePro format

        Args:
            candidate_name: Candidate's full name
            job_title: Job position title
            job_id: Job ID/reference
            overall_score: Overall percentage score
            criteria_scores: Dictionary of criteria with scores
            score_breakdown: List of scoring breakdown items
            ai_summary: AI evaluation summary text
            strengths: List of candidate strengths
            gaps: List of candidate gaps
            required_score: Minimum required score (default 65%)
            preferred_score: Preferred score (default 100%)

        Returns:
            PDF file as bytes
        """
        # Get styles
        styles = self._get_custom_styles()

        buffer = BytesIO()
        doc = SimpleDocTemplate(
            buffer,
            pagesize=letter,
            rightMargin=50,
            leftMargin=50,
            topMargin=50,
            bottomMargin=50
        )

        story = []

        # Header Section
        story.extend(self._create_header(candidate_name, job_title, job_id, required_score, preferred_score, styles))

        # Screening Criteria Table - matching reference format
        section_header_data = [[
            Paragraph("<font size=11 color='#1e40af'><b>Job Description Screening Criteria</b></font>", styles['base']['Normal']),
            Paragraph("<font size=11 color='#1e40af'><b>Resume Evaluation :</b></font>", styles['base']['Normal'])
        ]]
        section_header_table = Table(section_header_data, colWidths=[4*inch, 3*inch])
        section_header_table.setStyle(TableStyle([
            ('ALIGN', (0, 0), (0, 0), 'LEFT'),
            ('ALIGN', (1, 0), (1, 0), 'RIGHT'),
            ('BOTTOMPADDING', (0, 0), (-1, -1), 8),
        ]))
        story.append(section_header_table)
        story.append(Spacer(1, 0.1 * inch))
        story.extend(self._create_criteria_table(score_breakdown, styles))

        # Total Score Box - matching reference format
        story.append(Spacer(1, 0.15 * inch))
        total_box = Table([[
            Paragraph(f'<font size=10><b>Total percentage for Required and Preferred:</b></font>', styles['body_text']),
            Paragraph(f'<font size=11 color="#1e40af"><b>{int(overall_score)} %</b></font>', styles['body_text'])
        ]], colWidths=[5.5*inch, 1.5*inch])
        total_box.setStyle(TableStyle([
            ('BACKGROUND', (0, 0), (-1, -1), colors.HexColor('#f8fafc')),  # Very light gray
            ('BOX', (0, 0), (-1, -1), 1, colors.HexColor('#e2e8f0')),  # Light border
            ('ALIGN', (0, 0), (0, 0), 'RIGHT'),
            ('ALIGN', (1, 0), (1, 0), 'CENTER'),
            ('TOPPADDING', (0, 0), (-1, -1), 8),
            ('BOTTOMPADDING', (0, 0), (-1, -1), 8),
            ('RIGHTPADDING', (0, 0), (0, 0), 10),
        ]))
        story.append(total_box)

        # Screening Recommendation
        story.append(Spacer(1, 0.3 * inch))
        story.extend(self._create_recommendation_section(candidate_name, overall_score, required_score, styles))

        # AI Resume Evaluation (no Strengths/Gaps section - removed to match reference)
        story.append(Spacer(1, 0.3 * inch))
        story.extend(self._create_ai_evaluation_section(ai_summary, styles))

        # Build PDF with custom canvas for dynamic page numbering
        doc.build(story, canvasmaker=NumberedCanvas)

        pdf_data = buffer.getvalue()
        buffer.close()

        return pdf_data

    def _create_header(self, candidate_name, job_title, job_id, required_score, preferred_score, styles):
        """Create header section with title and candidate info"""
        elements = []

        # Logo/Brand name section - matching reference (just "Talentflow" with underline)
        elements.append(Paragraph("<font size=18 color='#1e40af'><b>Talentflow</b></font>", styles['base']['Normal']))
        # Add underline
        line_table = Table([['']], colWidths=[7*inch])
        line_table.setStyle(TableStyle([
            ('LINEBELOW', (0, 0), (-1, -1), 2, colors.HexColor('#f59e0b')),  # Orange/amber underline like reference
        ]))
        elements.append(line_table)
        elements.append(Spacer(1, 0.15 * inch))

        # Light blue header box
        date_str = datetime.now().strftime("%d-%m-%Y")
        header_data = [[
            Paragraph("<font size=12 color='#1e40af'><b>JD-Based Screening Report</b></font>", styles['base']['Normal']),
            Paragraph(f"<font size=9 color='#475569'><b>Date: {date_str}</b></font>", styles['base']['Normal'])
        ]]
        header_table = Table(header_data, colWidths=[4.5*inch, 2.5*inch])
        header_table.setStyle(TableStyle([
            ('BACKGROUND', (0, 0), (-1, -1), colors.HexColor('#e0f2fe')),  # Light blue bg
            ('ALIGN', (0, 0), (0, 0), 'LEFT'),
            ('ALIGN', (1, 0), (1, 0), 'RIGHT'),
            ('TOPPADDING', (0, 0), (-1, -1), 10),
            ('BOTTOMPADDING', (0, 0), (-1, -1), 10),
            ('LEFTPADDING', (0, 0), (-1, -1), 12),
            ('RIGHTPADDING', (0, 0), (-1, -1), 12),
            ('BOX', (0, 0), (-1, -1), 1, colors.HexColor('#93c5fd')),  # Light blue border
        ]))
        elements.append(header_table)
        elements.append(Spacer(1, 0.15 * inch))

        # Candidate info with light gray background
        info_data = [
            [
                Paragraph(f"<font size=9><b>Name</b> : {candidate_name}</font>", styles['base']['Normal']),
                Paragraph(f"<font size=9><b>Required Score</b> : {int(required_score)}%</font>", styles['base']['Normal'])
            ],
            [
                Paragraph(f"<font size=9><b>Job-ID / Position</b> : {job_id} / {job_title}</font>", styles['base']['Normal']),
                Paragraph(f"<font size=9><b>Preferred Score</b> : {int(preferred_score)}%</font>", styles['base']['Normal'])
            ]
        ]
        info_table = Table(info_data, colWidths=[3.5*inch, 3.5*inch])
        info_table.setStyle(TableStyle([
            ('BACKGROUND', (0, 0), (-1, -1), colors.HexColor('#f8fafc')),  # Very light gray
            ('TOPPADDING', (0, 0), (-1, -1), 6),
            ('BOTTOMPADDING', (0, 0), (-1, -1), 6),
            ('LEFTPADDING', (0, 0), (-1, -1), 10),
            ('RIGHTPADDING', (0, 0), (-1, -1), 10),
            ('BOX', (0, 0), (-1, -1), 0.5, colors.HexColor('#e2e8f0')),  # Light border
        ]))
        elements.append(info_table)
        elements.append(Spacer(1, 0.2 * inch))

        return elements

    def _create_criteria_table(self, score_breakdown, styles):
        """Create the scoring criteria table"""
        elements = []

        # Table header with smaller font - matching reference
        table_data = [[
            Paragraph("<font size=8><b>Evaluation<br/>Category</b></font>", styles['base']['Normal']),
            Paragraph("<font size=8><b>Rating<br/>Range</b></font>", styles['base']['Normal']),
            Paragraph("<font size=8><b>Score Reasoning</b></font>", styles['base']['Normal']),
            Paragraph("<font size=8><b>Total<br/>Score</b></font>", styles['base']['Normal'])
        ]]

        # Add each criterion
        for item in score_breakdown:
            category = item.get('category', 'N/A')
            score = item.get('score', 0)
            rating = item.get('rating', 0)
            reasoning = item.get('reasoning', 'No reasoning provided')
            requirement = item.get('requirement', 'Required')

            # Calculate rating from score if rating is not provided
            # Score is a percentage (0-100), rating should be out of 10
            if rating == 0 and score > 0:
                rating = min(10, round(score / 10))

            # Determine rating label and colors (text color + background color)
            rating_label, rating_text_color, rating_bg_color = self._get_rating_label_and_colors(rating)

            # Get requirement badge colors
            if requirement == "Required":
                req_text_color = "#be185d"  # Pink text
                req_bg_color = "#fce7f3"    # Light pink background
            else:
                req_text_color = "#7c3aed"  # Purple text
                req_bg_color = "#ede9fe"    # Light purple background

            # Category cell with rounded requirement badge
            category_text = Paragraph(f"<font size=8><b>{category}</b></font>", styles['base']['Normal'])
            req_badge = RoundedBadge(requirement, req_text_color, req_bg_color, font_size=7, padding_x=6, padding_y=3)
            category_cell = Table([[category_text], [req_badge]], colWidths=[1.1*inch])
            category_cell.setStyle(TableStyle([
                ('ALIGN', (0, 0), (-1, -1), 'LEFT'),
                ('VALIGN', (0, 0), (-1, -1), 'TOP'),
                ('TOPPADDING', (0, 0), (-1, -1), 0),
                ('BOTTOMPADDING', (0, 0), (-1, -1), 0),
                ('LEFTPADDING', (0, 0), (-1, -1), 0),
                ('RIGHTPADDING', (0, 0), (-1, -1), 0),
            ]))

            # Rating cell with rounded colored badge
            rating_badge = RoundedBadge(rating_label, rating_text_color, rating_bg_color, font_size=8, padding_x=8, padding_y=4)

            table_data.append([
                category_cell,
                rating_badge,
                Paragraph(f'<font size=8>{reasoning}</font>', styles['base']['Normal']),
                Paragraph(f"<font size=9><b>{rating} /10</b></font>", styles['base']['Normal'])
            ])

        # Create table
        criteria_table = Table(
            table_data,
            colWidths=[1.2*inch, 0.9*inch, 4*inch, 0.7*inch]
        )

        # Style the table with light blue header
        style = [
            ('BACKGROUND', (0, 0), (-1, 0), colors.HexColor('#dbeafe')),  # Light blue header
            ('TEXTCOLOR', (0, 0), (-1, 0), colors.HexColor('#1e40af')),  # Dark blue text
            ('ALIGN', (0, 0), (-1, 0), 'CENTER'),
            ('FONTNAME', (0, 0), (-1, 0), 'Helvetica-Bold'),
            ('FONTSIZE', (0, 0), (-1, 0), 8),
            ('BOTTOMPADDING', (0, 0), (-1, 0), 8),
            ('TOPPADDING', (0, 0), (-1, 0), 8),
            ('BOX', (0, 0), (-1, -1), 1, colors.HexColor('#93c5fd')),  # Light blue border
            ('INNERGRID', (0, 0), (-1, -1), 0.5, colors.HexColor('#e2e8f0')),  # Light gray grid
            ('VALIGN', (0, 0), (-1, -1), 'TOP'),
            ('LEFTPADDING', (0, 0), (-1, -1), 6),
            ('RIGHTPADDING', (0, 0), (-1, -1), 6),
            ('TOPPADDING', (0, 1), (-1, -1), 6),
            ('BOTTOMPADDING', (0, 1), (-1, -1), 6),
        ]

        # Alternate row colors - very light
        for i in range(1, len(table_data)):
            if i % 2 == 0:
                style.append(('BACKGROUND', (0, i), (-1, i), colors.HexColor('#f8fafc')))  # Very light gray
            else:
                style.append(('BACKGROUND', (0, i), (-1, i), colors.white))

        criteria_table.setStyle(TableStyle(style))
        elements.append(criteria_table)

        return elements

    def _get_rating_label_and_colors(self, rating):
        """Get rating label, text color, and background color based on score - matching reference PDF"""
        if rating >= 9:
            # Excellent - Green
            return "Excellent", "#047857", "#d1fae5"  # Dark green text, light green bg
        elif rating >= 7:
            # Very Good - Teal/Cyan
            return "Very Good", "#0f766e", "#ccfbf1"  # Dark teal text, light teal bg
        elif rating >= 5:
            # Good - Blue
            return "Good", "#1d4ed8", "#dbeafe"  # Dark blue text, light blue bg
        elif rating >= 3:
            # Below Average - Pink/Red
            return "Below Average", "#be185d", "#fce7f3"  # Dark pink text, light pink bg
        else:
            # Poor - Red
            return "Poor", "#991b1b", "#fee2e2"  # Dark red text, light red bg

    def _create_recommendation_section(self, candidate_name, overall_score, required_score, styles):
        """Create screening recommendation section"""
        elements = []

        # Determine eligibility
        if overall_score >= required_score:
            status = "Eligible"
            status_color = "#059669"  # Green
        else:
            status = "Not Eligible"
            status_color = "#dc2626"  # Red

        # Section header - matching reference format
        elements.append(Paragraph("<font size=11 color='#1e40af'><b>Screening Recommendation</b></font>", styles['section_header']))
        elements.append(Spacer(1, 0.08 * inch))

        # Recommendation box - matching reference format
        recommendation_text = (
            f"<font size=9>According to the JD screening criteria, candidate <b>{candidate_name}</b> achieved an overall score of "
            f"<b>{int(overall_score)} %</b> and is considered as <font color='{status_color}'><b>{status}</b></font>.</font>"
        )

        rec_table = Table([[Paragraph(recommendation_text, styles['body_text'])]], colWidths=[7*inch])
        rec_table.setStyle(TableStyle([
            ('BACKGROUND', (0, 0), (-1, -1), colors.HexColor('#f8fafc')),  # Light gray background
            ('LINEBEFORE', (0, 0), (0, -1), 3, colors.HexColor('#6b7280')),  # Left border like reference
            ('TOPPADDING', (0, 0), (-1, -1), 12),
            ('BOTTOMPADDING', (0, 0), (-1, -1), 12),
            ('LEFTPADDING', (0, 0), (-1, -1), 15),
            ('RIGHTPADDING', (0, 0), (-1, -1), 12),
        ]))
        elements.append(rec_table)

        return elements

    def _create_strengths_gaps_section(self, strengths, gaps, styles):
        """Create strengths and gaps section"""
        elements = []

        # Create two-column layout for strengths and gaps - lighter colors
        col_data = []

        # Strengths column - softer green
        strengths_content = '<font size=9 color="#059669"><b>✓ Key Strengths</b></font><br/><br/>'
        if strengths:
            for strength in strengths[:5]:  # Limit to 5 items
                strengths_content += f'<font size=8 color="#374151">• {strength}</font><br/>'
        else:
            strengths_content += '<font size=8 color="#9ca3af">No specific strengths identified</font>'

        # Gaps column - softer amber/orange
        gaps_content = '<font size=9 color="#d97706"><b>⚠ Areas for Improvement</b></font><br/><br/>'
        if gaps:
            for gap in gaps[:5]:  # Limit to 5 items
                gaps_content += f'<font size=8 color="#374151">• {gap}</font><br/>'
        else:
            gaps_content += '<font size=8 color="#9ca3af">No significant gaps identified</font>'

        col_data = [[
            Paragraph(strengths_content, styles['body_text']),
            Paragraph(gaps_content, styles['body_text'])
        ]]

        col_table = Table(col_data, colWidths=[3.4*inch, 3.4*inch])
        col_table.setStyle(TableStyle([
            ('BACKGROUND', (0, 0), (0, 0), colors.HexColor('#f0fdf4')),  # Very light green
            ('BACKGROUND', (1, 0), (1, 0), colors.HexColor('#fffbeb')),  # Very light amber
            ('BOX', (0, 0), (0, 0), 1, colors.HexColor('#86efac')),  # Light green border
            ('BOX', (1, 0), (1, 0), 1, colors.HexColor('#fcd34d')),  # Light amber border
            ('VALIGN', (0, 0), (-1, -1), 'TOP'),
            ('TOPPADDING', (0, 0), (-1, -1), 10),
            ('BOTTOMPADDING', (0, 0), (-1, -1), 10),
            ('LEFTPADDING', (0, 0), (-1, -1), 10),
            ('RIGHTPADDING', (0, 0), (-1, -1), 10),
        ]))
        elements.append(col_table)

        return elements

    def _create_ai_evaluation_section(self, ai_summary, styles):
        """Create AI Resume Evaluation section"""
        elements = []

        # Section header - matching reference format
        elements.append(Paragraph("<font size=11 color='#1e40af'><b>AI Resume Evaluation</b></font>", styles['section_header']))
        elements.append(Spacer(1, 0.08 * inch))

        # Format AI summary to be more structured
        if ai_summary and ai_summary != "No evaluation available":
            # Split into paragraphs if it's too long
            paragraphs = ai_summary.split('\n')
            formatted_text = '<br/>'.join([p.strip() for p in paragraphs if p.strip()])
        else:
            formatted_text = "AI evaluation is being processed. Please check back later for detailed insights."

        # AI evaluation box with left border - matching reference
        ai_content = f'<font size=9 color="#374151">{formatted_text}</font>'

        ai_table = Table([[Paragraph(ai_content, styles['body_text'])]], colWidths=[7*inch])
        ai_table.setStyle(TableStyle([
            ('BACKGROUND', (0, 0), (-1, -1), colors.HexColor('#f8fafc')),  # Very light gray
            ('LINEBEFORE', (0, 0), (0, -1), 3, colors.HexColor('#3b82f6')),  # Blue left border like reference
            ('TOPPADDING', (0, 0), (-1, -1), 12),
            ('BOTTOMPADDING', (0, 0), (-1, -1), 12),
            ('LEFTPADDING', (0, 0), (-1, -1), 15),
            ('RIGHTPADDING', (0, 0), (-1, -1), 12),
        ]))
        elements.append(ai_table)

        return elements


# Singleton instance
pdf_scorecard_service = PDFScorecardService()

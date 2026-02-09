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
        """Get custom paragraph styles - Odoo-like fonts (compact for one page)"""
        styles = getSampleStyleSheet()

        # Title style - compact
        custom_title = ParagraphStyle(
            name='PDFCustomTitle',
            parent=styles['Heading1'],
            fontSize=16,  # Smaller to save space
            textColor=colors.HexColor('#2563eb'),
            spaceAfter=4,
            alignment=TA_LEFT,
            fontName='Helvetica-Bold',
            leading=18
        )

        # Section headers - compact
        section_header = ParagraphStyle(
            name='PDFSectionHeader',
            parent=styles['Heading2'],
            fontSize=11,  # Smaller for compactness
            textColor=colors.HexColor('#2563eb'),
            spaceAfter=3,
            spaceBefore=4,
            fontName='Helvetica-Bold',
            leading=13
        )

        # Body text - compact with better spacing
        body_text = ParagraphStyle(
            name='PDFBodyText',
            parent=styles['Normal'],
            fontSize=9,  # Smaller like Odoo
            leading=13,  # Increased line spacing for readability
            alignment=TA_LEFT,
            textColor=colors.HexColor('#000000'),
            fontName='Helvetica',
            wordSpace=0.5  # Better word spacing
        )

        # Small text
        small_text = ParagraphStyle(
            name='PDFSmallText',
            parent=styles['Normal'],
            fontSize=8,
            leading=10,
            textColor=colors.HexColor('#1f2937'),
            fontName='Helvetica'
        )

        # Table text style
        table_text = ParagraphStyle(
            name='PDFTableText',
            parent=styles['Normal'],
            fontSize=8,  # Smaller for table compactness
            leading=10,
            textColor=colors.HexColor('#000000'),
            fontName='Helvetica'
        )

        return {
            'base': styles,
            'custom_title': custom_title,
            'section_header': section_header,
            'body_text': body_text,
            'small_text': small_text,
            'table_text': table_text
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
        jd_version: int = 1,
        required_score: float = 65.0,
        preferred_score: float = 100.0
    ) -> bytes:
        """
        Generate PDF scorecard matching HirePro format

        Args:
            candidate_name: Candidate's full name
            job_title: Job position title
            job_id: Job ID/reference
            jd_version: JD version number (e.g., 1 for v1, 2 for v2)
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
        story.extend(self._create_header(candidate_name, job_title, job_id, jd_version, overall_score, required_score, preferred_score, styles))

        # Screening Criteria Table header - compact
        section_header_data = [[
            Paragraph("<font face='Helvetica-Bold' size=11 color='#2563eb'>Job Description Screening Criteria</font>", styles['base']['Normal'])
        ]]
        section_header_table = Table(section_header_data, colWidths=[6.8*inch])
        section_header_table.setStyle(TableStyle([
            ('ALIGN', (0, 0), (0, 0), 'LEFT'),
            ('BOTTOMPADDING', (0, 0), (-1, -1), 4),
        ]))
        story.append(section_header_table)
        story.append(Spacer(1, 0.05 * inch))
        story.extend(self._create_criteria_table(score_breakdown, styles))

        # Total Score Box - removed since overall score now in header
        # Screening Recommendation
        story.append(Spacer(1, 0.1 * inch))
        story.extend(self._create_recommendation_section(candidate_name, overall_score, required_score, styles))

        # AI Resume Evaluation - compact spacing
        story.append(Spacer(1, 0.1 * inch))
        story.extend(self._create_ai_evaluation_section(ai_summary, styles))

        # Build PDF with custom canvas for dynamic page numbering
        doc.build(story, canvasmaker=NumberedCanvas)

        pdf_data = buffer.getvalue()
        buffer.close()

        return pdf_data

    def _create_header(self, candidate_name, job_title, job_id, jd_version, overall_score, required_score, preferred_score, styles):
        """Create header section with 3-column layout - no borders"""
        elements = []

        # Talentflow logo/header - compact
        elements.append(Paragraph("<font face='Helvetica-Bold' size=16 color='#2563eb'>Talentflow</font>", styles['base']['Normal']))

        # Orange underline
        line_table = Table([['']], colWidths=[6.8*inch])
        line_table.setStyle(TableStyle([
            ('LINEBELOW', (0, 0), (-1, -1), 2, colors.HexColor('#f59e0b')),
        ]))
        elements.append(line_table)
        elements.append(Spacer(1, 0.08 * inch))

        # Blue header box - compact
        date_str = datetime.now().strftime("%d-%m-%Y")
        header_data = [[
            Paragraph("<font face='Helvetica-Bold' size=10 color='#ffffff'>JD-Based Screening Report</font>", styles['base']['Normal']),
            Paragraph(f"<font face='Helvetica-Bold' size=10 color='#ffffff'>Date: {date_str}</font>", styles['base']['Normal'])
        ]]
        header_table = Table(header_data, colWidths=[4.8*inch, 2*inch])
        header_table.setStyle(TableStyle([
            ('BACKGROUND', (0, 0), (-1, -1), colors.HexColor('#3b82f6')),
            ('ALIGN', (0, 0), (0, 0), 'LEFT'),
            ('ALIGN', (1, 0), (1, 0), 'RIGHT'),
            ('TOPPADDING', (0, 0), (-1, -1), 6),
            ('BOTTOMPADDING', (0, 0), (-1, -1), 6),
            ('LEFTPADDING', (0, 0), (-1, -1), 12),
            ('RIGHTPADDING', (0, 0), (-1, -1), 12),
            ('ROUNDEDCORNERS', [5, 5, 5, 5]),
        ]))
        elements.append(header_table)
        elements.append(Spacer(1, 0.08 * inch))

        # 3-column layout: Column 1 (Candidate info with labels), Column 2 (Scores with labels), Column 3 (Overall Score)

        # Column 1: Candidate info with labels, Job-ID/Version/Position combined
        col1_data = [
            [
                Paragraph(f"<font face='Helvetica-Bold' size=9 color='#000000'>Name</font>", styles['base']['Normal']),
                Paragraph(f"<font face='Helvetica' size=9 color='#000000'>: &nbsp; {candidate_name}</font>", styles['base']['Normal'])
            ],
            [
                Paragraph(f"<font face='Helvetica-Bold' size=9 color='#000000'>Job-ID / Version / Position</font>", styles['base']['Normal']),
                Paragraph(f"<font face='Helvetica' size=9 color='#000000'>: &nbsp; {job_id} / v{jd_version} / {job_title}</font>", styles['base']['Normal'])
            ]
        ]
        col1_table = Table(col1_data, colWidths=[1.8*inch, 2.5*inch])
        col1_table.setStyle(TableStyle([
            ('VALIGN', (0, 0), (-1, -1), 'TOP'),
            ('TOPPADDING', (0, 0), (-1, -1), 3),
            ('BOTTOMPADDING', (0, 0), (-1, -1), 3),
            ('LEFTPADDING', (0, 0), (-1, -1), 0),
            ('RIGHTPADDING', (0, 0), (-1, -1), 0),
        ]))

        # Column 2: Required and Preferred scores with labels
        col2_data = [
            [
                Paragraph(f"<font face='Helvetica-Bold' size=9 color='#000000'>Required Score</font>", styles['base']['Normal']),
                Paragraph(f"<font face='Helvetica' size=9 color='#000000'>: &nbsp; {int(required_score)}%</font>", styles['base']['Normal'])
            ],
            [
                Paragraph(f"<font face='Helvetica-Bold' size=9 color='#000000'>Preferred Score</font>", styles['base']['Normal']),
                Paragraph(f"<font face='Helvetica' size=9 color='#000000'>: &nbsp; {int(preferred_score)}%</font>", styles['base']['Normal'])
            ]
        ]
        col2_table = Table(col2_data, colWidths=[1.3*inch, 0.7*inch])
        col2_table.setStyle(TableStyle([
            ('VALIGN', (0, 0), (-1, -1), 'TOP'),
            ('TOPPADDING', (0, 0), (-1, -1), 3),
            ('BOTTOMPADDING', (0, 0), (-1, -1), 3),
            ('LEFTPADDING', (0, 0), (-1, -1), 0),
            ('RIGHTPADDING', (0, 0), (-1, -1), 0),
        ]))

        # Column 3: Overall Score (merged across all rows)
        col3_content = Paragraph(f"<font face='Helvetica-Bold' size=24 color='#2563eb'>{int(overall_score)}%</font>", styles['base']['Normal'])

        # Combine all 3 columns - Column 3 spans all rows
        main_data = [[col1_table, col2_table, col3_content]]
        main_table = Table(main_data, colWidths=[3.8*inch, 2*inch, 1*inch])
        main_table.setStyle(TableStyle([
            ('VALIGN', (0, 0), (1, 0), 'TOP'),
            ('VALIGN', (2, 0), (2, 0), 'MIDDLE'),
            ('ALIGN', (2, 0), (2, 0), 'RIGHT'),
            ('TOPPADDING', (0, 0), (-1, -1), 0),
            ('BOTTOMPADDING', (0, 0), (-1, -1), 0),
            ('LEFTPADDING', (0, 0), (-1, -1), 0),
            ('RIGHTPADDING', (0, 0), (-1, -1), 0),
        ]))
        elements.append(main_table)
        elements.append(Spacer(1, 0.1 * inch))

        return elements

    def _create_criteria_table(self, score_breakdown, styles):
        """Create the scoring criteria table"""
        elements = []

        # Table header - compact
        table_data = [[
            Paragraph("<font face='Helvetica-Bold' size=8 color='#1e3a8a'>Evaluation<br/>Category</font>", styles['base']['Normal']),
            Paragraph("<font face='Helvetica-Bold' size=8 color='#1e3a8a'>Rating<br/>Range</font>", styles['base']['Normal']),
            Paragraph("<font face='Helvetica-Bold' size=8 color='#1e3a8a'>Score Reasoning</font>", styles['base']['Normal']),
            Paragraph("<font face='Helvetica-Bold' size=8 color='#1e3a8a'>Total<br/>Score</font>", styles['base']['Normal'])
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

            # Get requirement badge colors - matching reference
            if requirement == "Required":
                req_text_color = "#dc2626"  # Red text
                req_bg_color = "#fee2e2"    # Light red background
            else:
                req_text_color = "#7c3aed"  # Purple text
                req_bg_color = "#f3e8ff"    # Light purple background

            # Category cell with rounded requirement badge
            category_text = Paragraph(f"<font face='Helvetica-Bold' size=8 color='#000000'>{category}</font>", styles['base']['Normal'])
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
                Paragraph(f'<font face="Helvetica" size=8 color="#000000">{reasoning}</font>', styles['base']['Normal']),
                Paragraph(f"<font face='Helvetica-Bold' size=8 color='#000000'>{rating}/10</font>", styles['base']['Normal'])
            ])

        # Create table
        criteria_table = Table(
            table_data,
            colWidths=[1.2*inch, 1.1*inch, 3.8*inch, 0.7*inch]
        )

        # Style the table - compact for one page
        style = [
            ('BACKGROUND', (0, 0), (-1, 0), colors.HexColor('#dbeafe')),
            ('ALIGN', (0, 0), (-1, 0), 'CENTER'),
            ('FONTNAME', (0, 0), (-1, 0), 'Helvetica-Bold'),
            ('FONTSIZE', (0, 0), (-1, 0), 8),
            ('BOTTOMPADDING', (0, 0), (-1, 0), 4),
            ('TOPPADDING', (0, 0), (-1, 0), 4),
            ('BOX', (0, 0), (-1, -1), 1, colors.HexColor('#3b82f6')),
            ('INNERGRID', (0, 0), (-1, -1), 0.5, colors.HexColor('#cbd5e1')),
            ('VALIGN', (0, 0), (-1, -1), 'MIDDLE'),
            ('LEFTPADDING', (0, 0), (-1, -1), 5),
            ('RIGHTPADDING', (0, 0), (-1, -1), 5),
            ('TOPPADDING', (0, 1), (-1, -1), 4),
            ('BOTTOMPADDING', (0, 1), (-1, -1), 4),
        ]

        # White background for all data rows - matching reference
        for i in range(1, len(table_data)):
            style.append(('BACKGROUND', (0, i), (-1, i), colors.white))

        criteria_table.setStyle(TableStyle(style))
        elements.append(criteria_table)

        return elements

    def _get_rating_label_and_colors(self, rating):
        """Get rating label and colors - matching reference exactly"""
        if rating >= 9:
            # Excellent - Green (matching reference)
            return "Excellent", "#15803d", "#dcfce7"  # Green text, light green bg
        elif rating >= 7:
            # Average - Yellow/Amber (matching reference)
            return "Average", "#b45309", "#fef3c7"  # Amber text, light yellow bg
        elif rating >= 5:
            # Good - Blue
            return "Good", "#1d4ed8", "#dbeafe"  # Blue text, light blue bg
        elif rating >= 3:
            # Below Average - Pink/Orange (matching reference)
            return "Below Average", "#c2410c", "#fed7aa"  # Orange text, light orange bg
        else:
            # Poor - Red
            return "Poor", "#991b1b", "#fee2e2"  # Red text, light red bg

    def _create_recommendation_section(self, candidate_name, overall_score, required_score, styles):
        """Create screening recommendation section - matching reference exactly"""
        elements = []

        # Determine eligibility dynamically based on overall score
        if overall_score >= 50:  # Passing grade threshold
            status = "Eligible"
            status_color = "#16a34a"  # Green
        else:
            status = "Not Eligible"
            status_color = "#dc2626"  # Red

        # Section header - compact
        elements.append(Paragraph("<font face='Helvetica-Bold' size=11 color='#2563eb'>Screening Recommendation</font>", styles['section_header']))
        elements.append(Spacer(1, 0.05 * inch))

        # Recommendation text - better readability with word spacing
        recommendation_text = (
            f"<font face='Helvetica' size=9 color='#000000'>"
            f"According to the JD screening criteria, candidate "
            f"<b>{candidate_name}</b> achieved an overall score of "
            f"<b>{int(overall_score)}%</b> and is considered as "
            f"<b><font color='{status_color}'>{status}</font></b>."
            f"</font>"
        )

        # Recommendation box - better spacing
        rec_paragraph = Paragraph(recommendation_text, styles['body_text'])
        rec_table = Table([[rec_paragraph]], colWidths=[6.8*inch])
        rec_table.setStyle(TableStyle([
            ('BACKGROUND', (0, 0), (-1, -1), colors.HexColor('#eff6ff')),
            ('LINEBEFORE', (0, 0), (0, -1), 3, colors.HexColor('#3b82f6')),
            ('TOPPADDING', (0, 0), (-1, -1), 8),
            ('BOTTOMPADDING', (0, 0), (-1, -1), 8),
            ('LEFTPADDING', (0, 0), (-1, -1), 12),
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
        """Create AI Resume Evaluation section - matching reference"""
        elements = []

        # Section header - compact
        elements.append(Paragraph("<font face='Helvetica-Bold' size=11 color='#2563eb'>AI Resume Evaluation</font>", styles['section_header']))
        elements.append(Spacer(1, 0.05 * inch))

        # Format AI summary with better spacing
        if ai_summary and ai_summary != "No evaluation available":
            paragraphs = ai_summary.split('\n')
            formatted_text = '<br/><br/>'.join([p.strip() for p in paragraphs if p.strip()])
        else:
            formatted_text = "AI evaluation is being processed. Please check back later for detailed insights."

        # AI evaluation box - better spacing
        ai_content = f'<font face="Helvetica" size=9 color="#000000">{formatted_text}</font>'

        ai_table = Table([[Paragraph(ai_content, styles['body_text'])]], colWidths=[6.8*inch])
        ai_table.setStyle(TableStyle([
            ('BACKGROUND', (0, 0), (-1, -1), colors.HexColor('#eff6ff')),
            ('LINEBEFORE', (0, 0), (0, -1), 3, colors.HexColor('#3b82f6')),
            ('TOPPADDING', (0, 0), (-1, -1), 8),
            ('BOTTOMPADDING', (0, 0), (-1, -1), 8),
            ('LEFTPADDING', (0, 0), (-1, -1), 12),
            ('RIGHTPADDING', (0, 0), (-1, -1), 12),
        ]))
        elements.append(ai_table)

        return elements


# Singleton instance
pdf_scorecard_service = PDFScorecardService()

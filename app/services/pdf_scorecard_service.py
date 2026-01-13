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
from reportlab.platypus import SimpleDocTemplate, Table, TableStyle, Paragraph, Spacer, Image
from reportlab.lib.enums import TA_LEFT, TA_CENTER, TA_RIGHT, TA_JUSTIFY
from io import BytesIO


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

        # Screening Criteria Table
        story.append(Paragraph("Evaluation Criteria & Scoring", styles['section_header']))
        story.append(Spacer(1, 0.1 * inch))
        story.extend(self._create_criteria_table(score_breakdown, styles))

        # Total Score Box - light blue style
        story.append(Spacer(1, 0.15 * inch))
        total_box = Table([[
            Paragraph(f'<font size=11 color="#1e40af"><b>Overall Match Score: {int(overall_score)}%</b></font>', styles['body_text'])
        ]], colWidths=[7*inch])
        total_box.setStyle(TableStyle([
            ('BACKGROUND', (0, 0), (-1, -1), colors.HexColor('#eff6ff')),  # Very light blue
            ('BOX', (0, 0), (-1, -1), 1, colors.HexColor('#93c5fd')),  # Light blue border
            ('ALIGN', (0, 0), (-1, -1), 'CENTER'),
            ('TOPPADDING', (0, 0), (-1, -1), 8),
            ('BOTTOMPADDING', (0, 0), (-1, -1), 8),
        ]))
        story.append(total_box)

        # Screening Recommendation
        story.append(Spacer(1, 0.3 * inch))
        story.extend(self._create_recommendation_section(candidate_name, overall_score, required_score, styles))

        # Strengths and Gaps (if available)
        if strengths or gaps:
            story.append(Spacer(1, 0.3 * inch))
            story.extend(self._create_strengths_gaps_section(strengths, gaps, styles))

        # AI Resume Evaluation
        story.append(Spacer(1, 0.3 * inch))
        story.extend(self._create_ai_evaluation_section(ai_summary, styles))

        # Footer
        story.append(Spacer(1, 0.5 * inch))
        story.extend(self._create_footer(styles))

        # Build PDF
        doc.build(story)

        pdf_data = buffer.getvalue()
        buffer.close()

        return pdf_data

    def _create_header(self, candidate_name, job_title, job_id, required_score, preferred_score, styles):
        """Create header section with title and candidate info"""
        elements = []

        # Logo and Company name section
        logo_table_data = [[
            Paragraph("<font size=14 color='#64748b'><b>TalentFlow</b></font>", styles['base']['Normal']),
            Paragraph("<font size=8 color='#94a3b8'>AI-Powered Recruitment Platform</font>", styles['base']['Normal'])
        ]]
        logo_table = Table(logo_table_data, colWidths=[3*inch, 4*inch])
        logo_table.setStyle(TableStyle([
            ('ALIGN', (0, 0), (0, 0), 'LEFT'),
            ('ALIGN', (1, 0), (1, 0), 'RIGHT'),
            ('VALIGN', (0, 0), (-1, -1), 'MIDDLE'),
            ('BOTTOMPADDING', (0, 0), (-1, -1), 6),
        ]))
        elements.append(logo_table)
        elements.append(Spacer(1, 0.08 * inch))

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

        # Table header with smaller font
        table_data = [[
            Paragraph("<font size=8><b>Evaluation<br/>Category</b></font>", styles['base']['Normal']),
            Paragraph("<font size=8><b>Rating</b></font>", styles['base']['Normal']),
            Paragraph("<font size=8><b>Score Reasoning</b></font>", styles['base']['Normal']),
            Paragraph("<font size=8><b>Score</b></font>", styles['base']['Normal'])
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

            # Determine rating label and color
            rating_label, rating_color = self._get_rating_label_and_color(rating)

            # Category cell with requirement badge - smaller font
            category_html = f"<font size=8><b>{category}</b></font><br/>"
            if requirement == "Required":
                category_html += '<font size=7 color="#059669"><b>Required</b></font>'
            else:
                category_html += '<font size=7 color="#8b5cf6"><b>Preferred</b></font>'

            table_data.append([
                Paragraph(category_html, styles['base']['Normal']),
                Paragraph(f'<font size=8 color="{rating_color}"><b>{rating_label}</b></font>', styles['base']['Normal']),
                Paragraph(f'<font size=8>{reasoning}</font>', styles['base']['Normal']),
                Paragraph(f"<font size=9><b>{rating}/10</b></font>", styles['base']['Normal'])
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

    def _get_rating_label_and_color(self, rating):
        """Get rating label and color based on score"""
        if rating >= 9:
            return "Excellent", "#10b981"
        elif rating >= 7:
            return "Very Good", "#3b82f6"
        elif rating >= 5:
            return "Good", "#f59e0b"
        elif rating >= 3:
            return "Below Average", "#ef4444"
        else:
            return "Poor", "#991b1b"

    def _create_recommendation_section(self, candidate_name, overall_score, required_score, styles):
        """Create screening recommendation section"""
        elements = []

        # Determine eligibility - softer colors
        if overall_score >= required_score:
            status = "ELIGIBLE"
            status_color = "#059669"  # Softer green
            bg_color = "#ecfdf5"  # Very light green
            border_color = "#86efac"
            icon = "✓"
        else:
            status = "NOT ELIGIBLE"
            status_color = "#dc2626"  # Softer red
            bg_color = "#fef2f2"  # Very light red
            border_color = "#fca5a5"
            icon = "✗"

        # Section header
        elements.append(Paragraph("<font size=10><b>Screening Recommendation</b></font>", styles['section_header']))
        elements.append(Spacer(1, 0.08 * inch))

        # Recommendation box with softer border
        recommendation_text = (
            f'<font size=10 color="{status_color}"><b>{icon} {status}</b></font><br/><br/>'
            f"<font size=9>Based on the job description screening criteria, <b>{candidate_name}</b> "
            f"achieved an overall match score of <b>{int(overall_score)}%</b>.</font><br/><br/>"
            f'<font size=8 color="#6b7280">Required Score: {int(required_score)}% | Candidate Score: {int(overall_score)}%</font>'
        )

        rec_table = Table([[Paragraph(recommendation_text, styles['body_text'])]], colWidths=[7*inch])
        rec_table.setStyle(TableStyle([
            ('BACKGROUND', (0, 0), (-1, -1), colors.HexColor(bg_color)),
            ('BOX', (0, 0), (-1, -1), 1, colors.HexColor(border_color)),
            ('TOPPADDING', (0, 0), (-1, -1), 12),
            ('BOTTOMPADDING', (0, 0), (-1, -1), 12),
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
        """Create AI Resume Evaluation section"""
        elements = []

        # Section header - smaller
        elements.append(Paragraph("<font size=10><b>AI-Powered Analysis</b></font>", styles['section_header']))
        elements.append(Spacer(1, 0.08 * inch))

        # Format AI summary to be more structured
        if ai_summary and ai_summary != "No evaluation available":
            # Split into paragraphs if it's too long
            paragraphs = ai_summary.split('\n')
            formatted_text = '<br/>'.join([p.strip() for p in paragraphs if p.strip()])
        else:
            formatted_text = "AI evaluation is being processed. Please check back later for detailed insights."

        # AI evaluation box with light blue border
        ai_content = f'<font size=8 color="#374151">{formatted_text}</font>'

        ai_table = Table([[Paragraph(ai_content, styles['body_text'])]], colWidths=[7*inch])
        ai_table.setStyle(TableStyle([
            ('BACKGROUND', (0, 0), (-1, -1), colors.HexColor('#f8fafc')),  # Very light gray
            ('BOX', (0, 0), (-1, -1), 1, colors.HexColor('#cbd5e1')),  # Light slate border
            ('TOPPADDING', (0, 0), (-1, -1), 10),
            ('BOTTOMPADDING', (0, 0), (-1, -1), 10),
            ('LEFTPADDING', (0, 0), (-1, -1), 10),
            ('RIGHTPADDING', (0, 0), (-1, -1), 10),
        ]))
        elements.append(ai_table)

        return elements

    def _create_footer(self, styles):
        """Create footer with contact info"""
        elements = []

        # Horizontal line
        elements.append(Spacer(1, 0.08 * inch))

        footer_data = [[
            Paragraph('<font size=7 color="#9ca3af">Generated by <b>TalentFlow</b> | AI-Powered Recruitment Platform</font>', styles['base']['Normal']),
            Paragraph(f'<font size=7 color="#9ca3af">Page 1 of 1 | {datetime.now().strftime("%B %d, %Y")}</font>', styles['base']['Normal'])
        ]]

        footer_table = Table(footer_data, colWidths=[4*inch, 3*inch])
        footer_table.setStyle(TableStyle([
            ('ALIGN', (0, 0), (0, 0), 'LEFT'),
            ('ALIGN', (1, 0), (1, 0), 'RIGHT'),
            ('LINEABOVE', (0, 0), (-1, 0), 0.5, colors.HexColor('#e2e8f0')),  # Light border
            ('TOPPADDING', (0, 0), (-1, -1), 8),
        ]))
        elements.append(footer_table)

        return elements


# Singleton instance
pdf_scorecard_service = PDFScorecardService()

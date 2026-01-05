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

        # Define custom styles inline
        custom_title = ParagraphStyle(
            name='PDFCustomTitle',
            parent=styles['Heading1'],
            fontSize=24,
            textColor=colors.HexColor('#1e40af'),
            spaceAfter=12,
            alignment=TA_CENTER
        )

        section_header = ParagraphStyle(
            name='PDFSectionHeader',
            parent=styles['Heading2'],
            fontSize=14,
            textColor=colors.HexColor('#1e40af'),
            spaceAfter=6,
            spaceBefore=12,
            fontName='Helvetica-Bold'
        )

        body_text = ParagraphStyle(
            name='PDFBodyText',
            parent=styles['Normal'],
            fontSize=10,
            leading=14,
            alignment=TA_JUSTIFY
        )

        small_text = ParagraphStyle(
            name='PDFSmallText',
            parent=styles['Normal'],
            fontSize=8,
            textColor=colors.grey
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

        # Total Score Box
        story.append(Spacer(1, 0.2 * inch))
        total_box = Table([[
            Paragraph(f'<font size=12><b>Overall Match Score: {int(overall_score)}%</b></font>', styles['body_text'])
        ]], colWidths=[7*inch])
        total_box.setStyle(TableStyle([
            ('BACKGROUND', (0, 0), (-1, -1), colors.HexColor('#f3f4f6')),
            ('BOX', (0, 0), (-1, -1), 2, colors.HexColor('#1e40af')),
            ('ALIGN', (0, 0), (-1, -1), 'CENTER'),
            ('TOPPADDING', (0, 0), (-1, -1), 10),
            ('BOTTOMPADDING', (0, 0), (-1, -1), 10),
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
            Paragraph("<font size=20><b>TalentFlow</b></font>", styles['base']['Normal']),
            Paragraph("<font size=10 color='#666666'>AI-Powered Recruitment Platform</font>", styles['base']['Normal'])
        ]]
        logo_table = Table(logo_table_data, colWidths=[3*inch, 4*inch])
        logo_table.setStyle(TableStyle([
            ('ALIGN', (0, 0), (0, 0), 'LEFT'),
            ('ALIGN', (1, 0), (1, 0), 'RIGHT'),
            ('VALIGN', (0, 0), (-1, -1), 'MIDDLE'),
            ('BOTTOMPADDING', (0, 0), (-1, -1), 8),
        ]))
        elements.append(logo_table)
        elements.append(Spacer(1, 0.1 * inch))

        # Blue header box
        date_str = datetime.now().strftime("%d-%m-%Y")
        header_data = [[
            Paragraph("<b>JD-Based Screening Report</b>", styles['base']['Heading1']),
            Paragraph(f"<b>Date: {date_str}</b>", styles['base']['Normal'])
        ]]
        header_table = Table(header_data, colWidths=[4.5*inch, 2.5*inch])
        header_table.setStyle(TableStyle([
            ('BACKGROUND', (0, 0), (-1, -1), colors.HexColor('#3b82f6')),
            ('TEXTCOLOR', (0, 0), (-1, -1), colors.white),
            ('ALIGN', (0, 0), (0, 0), 'LEFT'),
            ('ALIGN', (1, 0), (1, 0), 'RIGHT'),
            ('FONTNAME', (0, 0), (-1, -1), 'Helvetica-Bold'),
            ('FONTSIZE', (0, 0), (-1, -1), 16),
            ('TOPPADDING', (0, 0), (-1, -1), 12),
            ('BOTTOMPADDING', (0, 0), (-1, -1), 12),
            ('LEFTPADDING', (0, 0), (-1, -1), 12),
            ('RIGHTPADDING', (0, 0), (-1, -1), 12),
        ]))
        elements.append(header_table)
        elements.append(Spacer(1, 0.2 * inch))

        # Candidate info
        info_data = [
            [
                Paragraph(f"<b>Name</b> : {candidate_name}", styles['base']['Normal']),
                Paragraph(f"<b>Required Score</b> : {int(required_score)}%", styles['base']['Normal'])
            ],
            [
                Paragraph(f"<b>Job-ID / Position</b> : {job_id} / {job_title}", styles['base']['Normal']),
                Paragraph(f"<b>Preferred Score</b> : {int(preferred_score)}%", styles['base']['Normal'])
            ]
        ]
        info_table = Table(info_data, colWidths=[3.5*inch, 3.5*inch])
        info_table.setStyle(TableStyle([
            ('BACKGROUND', (0, 0), (-1, -1), colors.HexColor('#f3f4f6')),
            ('TOPPADDING', (0, 0), (-1, -1), 8),
            ('BOTTOMPADDING', (0, 0), (-1, -1), 8),
            ('LEFTPADDING', (0, 0), (-1, -1), 12),
            ('RIGHTPADDING', (0, 0), (-1, -1), 12),
        ]))
        elements.append(info_table)
        elements.append(Spacer(1, 0.3 * inch))

        return elements

    def _create_criteria_table(self, score_breakdown, styles):
        """Create the scoring criteria table"""
        elements = []

        # Table header
        table_data = [[
            Paragraph("<b>Evaluation<br/>Category</b>", styles['base']['Normal']),
            Paragraph("<b>Rating<br/>Range</b>", styles['base']['Normal']),
            Paragraph("<b>Score Reasoning</b>", styles['base']['Normal']),
            Paragraph("<b>Total<br/>Score</b>", styles['base']['Normal'])
        ]]

        # Add each criterion
        for item in score_breakdown:
            category = item.get('category', 'N/A')
            score = item.get('score', 0)
            rating = item.get('rating', 0)
            reasoning = item.get('reasoning', 'No reasoning provided')
            requirement = item.get('requirement', 'Required')

            # Determine rating label and color
            rating_label, rating_color = self._get_rating_label_and_color(rating)

            # Category cell with requirement badge
            category_html = f"<b>{category}</b><br/>"
            if requirement == "Required":
                category_html += '<font color="green"><b>Required</b></font>'
            else:
                category_html += '<font color="pink"><b>Preferred</b></font>'

            table_data.append([
                Paragraph(category_html, styles['base']['Normal']),
                Paragraph(f'<font color="{rating_color}"><b>{rating_label}</b></font>', styles['base']['Normal']),
                Paragraph(reasoning, styles['body_text']),
                Paragraph(f"<b>{score}/10</b>", styles['base']['Normal'])
            ])

        # Create table
        criteria_table = Table(
            table_data,
            colWidths=[1.2*inch, 1*inch, 3.8*inch, 0.8*inch]
        )

        # Style the table
        style = [
            ('BACKGROUND', (0, 0), (-1, 0), colors.HexColor('#1e40af')),
            ('TEXTCOLOR', (0, 0), (-1, 0), colors.white),
            ('ALIGN', (0, 0), (-1, 0), 'CENTER'),
            ('FONTNAME', (0, 0), (-1, 0), 'Helvetica-Bold'),
            ('FONTSIZE', (0, 0), (-1, 0), 10),
            ('BOTTOMPADDING', (0, 0), (-1, 0), 12),
            ('TOPPADDING', (0, 0), (-1, 0), 12),
            ('BOX', (0, 0), (-1, -1), 2, colors.HexColor('#1e40af')),
            ('INNERGRID', (0, 0), (-1, -1), 0.5, colors.HexColor('#d1d5db')),
            ('VALIGN', (0, 0), (-1, -1), 'TOP'),
            ('LEFTPADDING', (0, 0), (-1, -1), 8),
            ('RIGHTPADDING', (0, 0), (-1, -1), 8),
            ('TOPPADDING', (0, 1), (-1, -1), 10),
            ('BOTTOMPADDING', (0, 1), (-1, -1), 10),
        ]

        # Alternate row colors
        for i in range(1, len(table_data)):
            if i % 2 == 0:
                style.append(('BACKGROUND', (0, i), (-1, i), colors.HexColor('#f3f4f6')))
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

        # Determine eligibility
        if overall_score >= required_score:
            status = "ELIGIBLE"
            status_color = "#10b981"
            bg_color = "#d1fae5"
            icon = "✓"
        else:
            status = "NOT ELIGIBLE"
            status_color = "#ef4444"
            bg_color = "#fee2e2"
            icon = "✗"

        # Section header
        elements.append(Paragraph("<b>Screening Recommendation</b>", styles['section_header']))
        elements.append(Spacer(1, 0.1 * inch))

        # Recommendation box with border
        recommendation_text = (
            f'<font size=11><b>{icon} {status}</b></font><br/><br/>'
            f"Based on the job description screening criteria, <b>{candidate_name}</b> "
            f"achieved an overall match score of <b>{int(overall_score)}%</b>.<br/><br/>"
            f'<font color="#666666">Required Score: {int(required_score)}% | Candidate Score: {int(overall_score)}%</font>'
        )

        rec_table = Table([[Paragraph(recommendation_text, styles['body_text'])]], colWidths=[7*inch])
        rec_table.setStyle(TableStyle([
            ('BACKGROUND', (0, 0), (-1, -1), colors.HexColor(bg_color)),
            ('BOX', (0, 0), (-1, -1), 2, colors.HexColor(status_color)),
            ('TOPPADDING', (0, 0), (-1, -1), 16),
            ('BOTTOMPADDING', (0, 0), (-1, -1), 16),
            ('LEFTPADDING', (0, 0), (-1, -1), 16),
            ('RIGHTPADDING', (0, 0), (-1, -1), 16),
        ]))
        elements.append(rec_table)

        return elements

    def _create_strengths_gaps_section(self, strengths, gaps, styles):
        """Create strengths and gaps section"""
        elements = []

        # Create two-column layout for strengths and gaps
        col_data = []

        # Strengths column
        strengths_content = '<font size=11 color="#10b981"><b>✓ Key Strengths</b></font><br/><br/>'
        if strengths:
            for strength in strengths[:5]:  # Limit to 5 items
                strengths_content += f'<font size=9>• {strength}</font><br/>'
        else:
            strengths_content += '<font size=9 color="#666666">No specific strengths identified</font>'

        # Gaps column
        gaps_content = '<font size=11 color="#ef4444"><b>⚠ Areas for Improvement</b></font><br/><br/>'
        if gaps:
            for gap in gaps[:5]:  # Limit to 5 items
                gaps_content += f'<font size=9>• {gap}</font><br/>'
        else:
            gaps_content += '<font size=9 color="#666666">No significant gaps identified</font>'

        col_data = [[
            Paragraph(strengths_content, styles['body_text']),
            Paragraph(gaps_content, styles['body_text'])
        ]]

        col_table = Table(col_data, colWidths=[3.4*inch, 3.4*inch])
        col_table.setStyle(TableStyle([
            ('BACKGROUND', (0, 0), (0, 0), colors.HexColor('#ecfdf5')),
            ('BACKGROUND', (1, 0), (1, 0), colors.HexColor('#fef2f2')),
            ('BOX', (0, 0), (0, 0), 1.5, colors.HexColor('#10b981')),
            ('BOX', (1, 0), (1, 0), 1.5, colors.HexColor('#ef4444')),
            ('VALIGN', (0, 0), (-1, -1), 'TOP'),
            ('TOPPADDING', (0, 0), (-1, -1), 12),
            ('BOTTOMPADDING', (0, 0), (-1, -1), 12),
            ('LEFTPADDING', (0, 0), (-1, -1), 12),
            ('RIGHTPADDING', (0, 0), (-1, -1), 12),
        ]))
        elements.append(col_table)

        return elements

    def _create_ai_evaluation_section(self, ai_summary, styles):
        """Create AI Resume Evaluation section"""
        elements = []

        # Section header
        elements.append(Paragraph("<b>AI-Powered Analysis</b>", styles['section_header']))
        elements.append(Spacer(1, 0.1 * inch))

        # Format AI summary to be more structured
        if ai_summary and ai_summary != "No evaluation available":
            # Split into paragraphs if it's too long
            paragraphs = ai_summary.split('\n')
            formatted_text = '<br/>'.join([p.strip() for p in paragraphs if p.strip()])
        else:
            formatted_text = "AI evaluation is being processed. Please check back later for detailed insights."

        # AI evaluation box with border
        ai_content = f'<font size=10>{formatted_text}</font>'

        ai_table = Table([[Paragraph(ai_content, styles['body_text'])]], colWidths=[7*inch])
        ai_table.setStyle(TableStyle([
            ('BACKGROUND', (0, 0), (-1, -1), colors.HexColor('#f0f9ff')),
            ('BOX', (0, 0), (-1, -1), 1.5, colors.HexColor('#3b82f6')),
            ('TOPPADDING', (0, 0), (-1, -1), 14),
            ('BOTTOMPADDING', (0, 0), (-1, -1), 14),
            ('LEFTPADDING', (0, 0), (-1, -1), 14),
            ('RIGHTPADDING', (0, 0), (-1, -1), 14),
        ]))
        elements.append(ai_table)

        return elements

    def _create_footer(self, styles):
        """Create footer with contact info"""
        elements = []

        # Horizontal line
        elements.append(Spacer(1, 0.1 * inch))

        footer_data = [[
            Paragraph('<font size=8 color="#666666">Generated by <b>TalentFlow</b> | AI-Powered Recruitment Platform</font>', styles['base']['Normal']),
            Paragraph(f'<font size=8 color="#666666">Page 1 of 1 | {datetime.now().strftime("%B %d, %Y")}</font>', styles['base']['Normal'])
        ]]

        footer_table = Table(footer_data, colWidths=[4*inch, 3*inch])
        footer_table.setStyle(TableStyle([
            ('ALIGN', (0, 0), (0, 0), 'LEFT'),
            ('ALIGN', (1, 0), (1, 0), 'RIGHT'),
            ('LINEABOVE', (0, 0), (-1, 0), 1.5, colors.HexColor('#e5e7eb')),
            ('TOPPADDING', (0, 0), (-1, -1), 10),
        ]))
        elements.append(footer_table)

        return elements


# Singleton instance
pdf_scorecard_service = PDFScorecardService()

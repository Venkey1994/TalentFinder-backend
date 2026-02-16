"""
Assessment PDF Report Template Service
AS-25: Template-driven, extensible PDF generation
"""
from io import BytesIO
from datetime import datetime
from typing import Dict, List, Any, Optional
from reportlab.lib import colors
from reportlab.lib.pagesizes import letter, A4
from reportlab.lib.styles import getSampleStyleSheet, ParagraphStyle
from reportlab.lib.units import inch
from reportlab.platypus import (
    SimpleDocTemplate, Paragraph, Spacer, Table, TableStyle,
    PageBreak, KeepTogether, Image, HRFlowable
)
from reportlab.lib.enums import TA_CENTER, TA_LEFT, TA_RIGHT, TA_JUSTIFY


class AssessmentPDFTemplate:
    """
    Template-driven PDF generator for assessment reports.
    Extensible design allows easy addition of new sections and tenant-specific branding.
    """

    def __init__(self, tenant_config: Optional[Dict] = None):
        """
        Initialize PDF template with optional tenant configuration.

        Args:
            tenant_config: Dict with branding info (logo, colors, footer text)
        """
        self.tenant_config = tenant_config or {}
        self.styles = getSampleStyleSheet()
        self._init_custom_styles()

    def _init_custom_styles(self):
        """Initialize custom paragraph styles for consistent formatting."""
        # Title style
        self.title_style = ParagraphStyle(
            'CustomTitle',
            parent=self.styles['Heading1'],
            fontSize=20,
            spaceAfter=12,
            alignment=TA_CENTER,
            textColor=colors.HexColor('#1a1a1a'),
            fontName='Helvetica-Bold'
        )

        # Subtitle style
        self.subtitle_style = ParagraphStyle(
            'CustomSubtitle',
            parent=self.styles['Normal'],
            fontSize=11,
            spaceAfter=8,
            alignment=TA_CENTER,
            textColor=colors.HexColor('#666666'),
            fontName='Helvetica'
        )

        # Section header style
        self.section_style = ParagraphStyle(
            'SectionHeader',
            parent=self.styles['Heading2'],
            fontSize=14,
            spaceBefore=16,
            spaceAfter=10,
            textColor=colors.HexColor('#2c5aa0'),
            fontName='Helvetica-Bold',
            borderPadding=5,
            backColor=colors.HexColor('#f0f4f8')
        )

        # Subsection header style
        self.subsection_style = ParagraphStyle(
            'SubsectionHeader',
            parent=self.styles['Heading3'],
            fontSize=12,
            spaceBefore=12,
            spaceAfter=8,
            textColor=colors.HexColor('#333333'),
            fontName='Helvetica-Bold'
        )

        # Body text style
        self.body_style = ParagraphStyle(
            'CustomBody',
            parent=self.styles['Normal'],
            fontSize=10,
            spaceAfter=6,
            textColor=colors.HexColor('#333333'),
            fontName='Helvetica',
            leading=14
        )

        # Metadata style
        self.metadata_style = ParagraphStyle(
            'Metadata',
            parent=self.styles['Normal'],
            fontSize=9,
            textColor=colors.HexColor('#888888'),
            fontName='Helvetica',
            alignment=TA_RIGHT
        )

    def generate(self, assessment_data: Dict[str, Any]) -> bytes:
        """
        Generate PDF report from assessment data.

        Args:
            assessment_data: Complete assessment data dictionary

        Returns:
            bytes: PDF file content
        """
        buffer = BytesIO()
        doc = SimpleDocTemplate(
            buffer,
            pagesize=A4,
            topMargin=0.75*inch,
            bottomMargin=0.75*inch,
            leftMargin=0.75*inch,
            rightMargin=0.75*inch
        )

        # Build document elements
        elements = []

        # Header
        elements.extend(self._render_header(assessment_data))
        elements.append(Spacer(1, 0.3*inch))

        # Metadata
        elements.extend(self._render_metadata(assessment_data))
        elements.append(Spacer(1, 0.2*inch))
        elements.append(HRFlowable(width="100%", thickness=1, color=colors.HexColor('#cccccc')))
        elements.append(Spacer(1, 0.2*inch))

        # Candidate Information
        elements.extend(self._render_candidate_info(assessment_data))
        elements.append(Spacer(1, 0.15*inch))

        # Job Description Summary
        elements.extend(self._render_jd_summary(assessment_data))
        elements.append(Spacer(1, 0.15*inch))

        # Assessment Overview
        elements.extend(self._render_assessment_overview(assessment_data))
        elements.append(Spacer(1, 0.15*inch))

        # Summary Statistics
        elements.extend(self._render_summary_statistics(assessment_data))
        elements.append(Spacer(1, 0.2*inch))

        # Section-wise Evaluations (NEW PAGE for detailed sections)
        if assessment_data.get("detailed_results"):
            elements.append(PageBreak())
            elements.extend(self._render_section_evaluations(assessment_data))

        # AI Reasoning & Feedback
        if assessment_data.get("ai_feedback"):
            elements.append(Spacer(1, 0.2*inch))
            elements.extend(self._render_ai_feedback(assessment_data))

        # Final Outcome
        elements.append(Spacer(1, 0.2*inch))
        elements.extend(self._render_final_outcome(assessment_data))

        # Footer
        elements.append(Spacer(1, 0.3*inch))
        elements.extend(self._render_footer(assessment_data))

        # Build PDF
        doc.build(elements)
        pdf_bytes = buffer.getvalue()
        buffer.close()

        return pdf_bytes

    def _render_header(self, data: Dict) -> List:
        """Render PDF header with title and tenant branding."""
        elements = []

        # Tenant logo (if provided)
        if self.tenant_config.get("logo_path"):
            # elements.append(Image(self.tenant_config["logo_path"], width=2*inch, height=0.5*inch))
            # elements.append(Spacer(1, 0.2*inch))
            pass

        # Title
        title = f"Assessment Report: {data.get('assessment_title', 'Untitled Assessment')}"
        elements.append(Paragraph(title, self.title_style))

        # JD Title
        if data.get('jd_title'):
            elements.append(Paragraph(f"Position: {data['jd_title']}", self.subtitle_style))

        return elements

    def _render_metadata(self, data: Dict) -> List:
        """Render report metadata (tenant, generated by, timestamp)."""
        elements = []

        metadata_items = []
        if data.get('tenant_name'):
            metadata_items.append(f"<b>Organization:</b> {data['tenant_name']}")
        if data.get('generated_by'):
            metadata_items.append(f"<b>Generated By:</b> {data['generated_by']}")

        timestamp = data.get('generated_at', datetime.utcnow())
        if isinstance(timestamp, datetime):
            timestamp = timestamp.strftime('%B %d, %Y at %H:%M UTC')
        metadata_items.append(f"<b>Generated:</b> {timestamp}")

        if data.get('report_id'):
            metadata_items.append(f"<b>Report ID:</b> {data['report_id']}")

        metadata_text = " | ".join(metadata_items)
        elements.append(Paragraph(metadata_text, self.metadata_style))

        return elements

    def _render_candidate_info(self, data: Dict) -> List:
        """Render detailed candidate information."""
        elements = []
        elements.append(Paragraph("Candidate Information", self.section_style))

        candidate = data.get('candidate', {})
        if not candidate:
            elements.append(Paragraph("Candidate information not available", self.body_style))
            return elements

        info_data = [
            ['Field', 'Value'],
            ['Name', candidate.get('name', 'N/A')],
            ['Email', candidate.get('email', 'N/A')],
            ['Phone', candidate.get('phone', 'N/A')],
            ['Invitation Sent', candidate.get('invited_at', 'N/A')],
            ['Assessment Started', candidate.get('started_at', 'N/A')],
            ['Assessment Completed', candidate.get('completed_at', 'N/A')],
            ['Time Taken', candidate.get('time_taken', 'N/A')],
        ]

        table = Table(info_data, colWidths=[2*inch, 4*inch])
        table.setStyle(TableStyle([
            ('BACKGROUND', (0, 0), (-1, 0), colors.HexColor('#2c5aa0')),
            ('TEXTCOLOR', (0, 0), (-1, 0), colors.white),
            ('ALIGN', (0, 0), (-1, -1), 'LEFT'),
            ('FONTNAME', (0, 0), (-1, 0), 'Helvetica-Bold'),
            ('FONTSIZE', (0, 0), (-1, -1), 9),
            ('BOTTOMPADDING', (0, 0), (-1, 0), 8),
            ('TOPPADDING', (0, 0), (-1, 0), 8),
            ('BACKGROUND', (0, 1), (-1, -1), colors.HexColor('#f9f9f9')),
            ('GRID', (0, 0), (-1, -1), 0.5, colors.HexColor('#cccccc')),
            ('TOPPADDING', (0, 1), (-1, -1), 6),
            ('BOTTOMPADDING', (0, 1), (-1, -1), 6),
        ]))
        elements.append(table)

        return elements

    def _render_jd_summary(self, data: Dict) -> List:
        """Render job description summary."""
        elements = []
        elements.append(Paragraph("Job Description Summary", self.section_style))

        jd = data.get('jd', {})
        if not jd:
            elements.append(Paragraph("Job description not available", self.body_style))
            return elements

        jd_data = [
            ['Field', 'Value'],
            ['Title', jd.get('title', 'N/A')],
            ['Department', jd.get('department', 'N/A')],
            ['Location', jd.get('location', 'N/A')],
            ['Experience Required', jd.get('experience', 'N/A')],
            ['Employment Type', jd.get('employment_type', 'N/A')],
        ]

        table = Table(jd_data, colWidths=[2*inch, 4*inch])
        table.setStyle(TableStyle([
            ('BACKGROUND', (0, 0), (-1, 0), colors.HexColor('#2c5aa0')),
            ('TEXTCOLOR', (0, 0), (-1, 0), colors.white),
            ('ALIGN', (0, 0), (-1, -1), 'LEFT'),
            ('FONTNAME', (0, 0), (-1, 0), 'Helvetica-Bold'),
            ('FONTSIZE', (0, 0), (-1, -1), 9),
            ('BOTTOMPADDING', (0, 0), (-1, 0), 8),
            ('TOPPADDING', (0, 0), (-1, 0), 8),
            ('BACKGROUND', (0, 1), (-1, -1), colors.HexColor('#f9f9f9')),
            ('GRID', (0, 0), (-1, -1), 0.5, colors.HexColor('#cccccc')),
            ('TOPPADDING', (0, 1), (-1, -1), 6),
            ('BOTTOMPADDING', (0, 1), (-1, -1), 6),
        ]))
        elements.append(table)

        return elements

    def _render_assessment_overview(self, data: Dict) -> List:
        """Render assessment configuration and overview."""
        elements = []
        elements.append(Paragraph("Assessment Overview", self.section_style))

        overview = data.get('assessment_overview', {})
        overview_data = [
            ['Field', 'Value'],
            ['Assessment Type', overview.get('type', 'N/A')],
            ['Total Sections', str(overview.get('total_sections', 'N/A'))],
            ['Total Questions', str(overview.get('total_questions', 'N/A'))],
            ['Total Duration', overview.get('total_duration', 'N/A')],
            ['Passing Threshold', f"{overview.get('passing_threshold', 'N/A')}%"],
            ['Proctoring Enabled', 'Yes' if overview.get('proctoring_enabled') else 'No'],
        ]

        table = Table(overview_data, colWidths=[2*inch, 4*inch])
        table.setStyle(TableStyle([
            ('BACKGROUND', (0, 0), (-1, 0), colors.HexColor('#2c5aa0')),
            ('TEXTCOLOR', (0, 0), (-1, 0), colors.white),
            ('ALIGN', (0, 0), (-1, -1), 'LEFT'),
            ('FONTNAME', (0, 0), (-1, 0), 'Helvetica-Bold'),
            ('FONTSIZE', (0, 0), (-1, -1), 9),
            ('BOTTOMPADDING', (0, 0), (-1, 0), 8),
            ('TOPPADDING', (0, 0), (-1, 0), 8),
            ('BACKGROUND', (0, 1), (-1, -1), colors.HexColor('#f9f9f9')),
            ('GRID', (0, 0), (-1, -1), 0.5, colors.HexColor('#cccccc')),
            ('TOPPADDING', (0, 1), (-1, -1), 6),
            ('BOTTOMPADDING', (0, 1), (-1, -1), 6),
        ]))
        elements.append(table)

        return elements

    def _render_summary_statistics(self, data: Dict) -> List:
        """Render summary statistics table."""
        elements = []
        elements.append(Paragraph("Performance Summary", self.section_style))

        stats = data.get('summary_stats', {})
        stats_data = [
            ['Metric', 'Score', 'Status'],
            ['Overall Score', f"{stats.get('overall_score', 0):.1f}%",
             '✓ PASS' if stats.get('passed') else '✗ FAIL'],
            ['HR Score', f"{stats.get('hr_score', 0):.1f}%",
             self._get_score_status(stats.get('hr_score', 0))],
            ['Technical Score', f"{stats.get('technical_score', 0):.1f}%",
             self._get_score_status(stats.get('technical_score', 0))],
            ['Coding Score', f"{stats.get('coding_score', 0):.1f}%",
             self._get_score_status(stats.get('coding_score', 0))],
        ]

        table = Table(stats_data, colWidths=[2.5*inch, 1.5*inch, 1.5*inch])
        table.setStyle(TableStyle([
            ('BACKGROUND', (0, 0), (-1, 0), colors.HexColor('#2c5aa0')),
            ('TEXTCOLOR', (0, 0), (-1, 0), colors.white),
            ('ALIGN', (0, 0), (-1, -1), 'CENTER'),
            ('FONTNAME', (0, 0), (-1, 0), 'Helvetica-Bold'),
            ('FONTSIZE', (0, 0), (-1, -1), 10),
            ('BOTTOMPADDING', (0, 0), (-1, 0), 10),
            ('TOPPADDING', (0, 0), (-1, 0), 10),
            ('BACKGROUND', (0, 1), (0, 1), colors.HexColor('#e8f4f8')),  # Overall row highlight
            ('FONTNAME', (0, 1), (-1, 1), 'Helvetica-Bold'),
            ('FONTSIZE', (0, 1), (-1, 1), 11),
            ('BACKGROUND', (0, 2), (-1, -1), colors.white),
            ('GRID', (0, 0), (-1, -1), 1, colors.HexColor('#cccccc')),
            ('TOPPADDING', (0, 1), (-1, -1), 8),
            ('BOTTOMPADDING', (0, 1), (-1, -1), 8),
        ]))
        elements.append(table)

        return elements

    def _render_section_evaluations(self, data: Dict) -> List:
        """Render detailed section-wise evaluations with questions and answers."""
        elements = []
        elements.append(Paragraph("Detailed Section Evaluations", self.section_style))
        elements.append(Spacer(1, 0.1*inch))

        sections = data.get('detailed_results', [])
        for idx, section in enumerate(sections):
            # Section header
            section_title = f"{section.get('section_name', 'Unknown Section')} - Score: {section.get('score', 0):.1f}%"
            elements.append(Paragraph(section_title, self.subsection_style))

            # Questions and answers
            questions = section.get('questions', [])
            for q_idx, question in enumerate(questions, 1):
                # Get score information
                points_earned = question.get('points_earned', 0)
                points_possible = question.get('points_possible', 10)
                score_text = f" [Score: {points_earned:.1f} / {points_possible:.1f}]"

                q_text = f"<b>Q{q_idx}:</b> {question.get('question_text', 'N/A')}{score_text}"
                elements.append(Paragraph(q_text, self.body_style))

                if question.get('question_type') == 'mcq' or question.get('question_type') == 'single_choice':
                    # MCQ answer
                    candidate_answer = question.get('candidate_answer', 'Not answered')
                    correct_answer = question.get('correct_answer', 'N/A')
                    is_correct = question.get('is_correct', False)

                    answer_text = f"<b>Answer:</b> {candidate_answer} {'✓' if is_correct else '✗'}"
                    elements.append(Paragraph(answer_text, self.body_style))
                    elements.append(Paragraph(f"<b>Correct Answer:</b> {correct_answer}", self.body_style))
                else:
                    # Text/coding answer
                    answer_text = question.get('candidate_answer', 'Not answered')
                    elements.append(Paragraph(f"<b>Answer:</b> {answer_text[:200]}...", self.body_style))

                # AI feedback for this question
                if question.get('ai_feedback'):
                    feedback_text = f"<i>AI Feedback: {question['ai_feedback']}</i>"
                    elements.append(Paragraph(feedback_text, self.body_style))

                elements.append(Spacer(1, 0.1*inch))

            elements.append(Spacer(1, 0.15*inch))

        return elements

    def _render_ai_feedback(self, data: Dict) -> List:
        """Render AI reasoning and overall feedback."""
        elements = []
        elements.append(Paragraph("AI Assessment & Recommendations", self.section_style))

        feedback = data.get('ai_feedback', {})

        # Overall assessment
        if feedback.get('overall_assessment'):
            elements.append(Paragraph("<b>Overall Assessment:</b>", self.subsection_style))
            elements.append(Paragraph(feedback['overall_assessment'], self.body_style))
            elements.append(Spacer(1, 0.1*inch))

        # Strengths
        if feedback.get('strengths'):
            elements.append(Paragraph("<b>Strengths:</b>", self.subsection_style))
            for strength in feedback['strengths']:
                elements.append(Paragraph(f"• {strength}", self.body_style))
            elements.append(Spacer(1, 0.1*inch))

        # Weaknesses
        if feedback.get('weaknesses'):
            elements.append(Paragraph("<b>Areas for Improvement:</b>", self.subsection_style))
            for weakness in feedback['weaknesses']:
                elements.append(Paragraph(f"• {weakness}", self.body_style))
            elements.append(Spacer(1, 0.1*inch))

        # Recommendations
        if feedback.get('recommendations'):
            elements.append(Paragraph("<b>Recommendations:</b>", self.subsection_style))
            elements.append(Paragraph(feedback['recommendations'], self.body_style))

        return elements

    def _render_final_outcome(self, data: Dict) -> List:
        """Render final pass/fail outcome with reasoning."""
        elements = []
        elements.append(Paragraph("Final Outcome", self.section_style))

        outcome = data.get('final_outcome', {})
        passed = outcome.get('passed', False)
        overall_score = outcome.get('overall_score', 0)

        # Status box
        status_color = colors.HexColor('#28a745') if passed else colors.HexColor('#dc3545')
        status_text = 'PASSED' if passed else 'FAILED'

        outcome_data = [
            ['Final Decision', status_text],
            ['Overall Score', f"{overall_score:.1f}%"],
            ['Passing Threshold', f"{outcome.get('threshold', 70)}%"],
            ['Hiring Recommendation', outcome.get('recommendation', 'N/A')],
        ]

        table = Table(outcome_data, colWidths=[2*inch, 3*inch])
        table.setStyle(TableStyle([
            ('BACKGROUND', (0, 0), (0, -1), colors.HexColor('#f0f0f0')),
            ('BACKGROUND', (1, 0), (1, 0), status_color),
            ('TEXTCOLOR', (1, 0), (1, 0), colors.white),
            ('ALIGN', (0, 0), (-1, -1), 'LEFT'),
            ('FONTNAME', (0, 0), (-1, -1), 'Helvetica-Bold'),
            ('FONTSIZE', (1, 0), (1, 0), 14),
            ('FONTSIZE', (0, 1), (-1, -1), 10),
            ('GRID', (0, 0), (-1, -1), 1, colors.HexColor('#cccccc')),
            ('TOPPADDING', (0, 0), (-1, -1), 8),
            ('BOTTOMPADDING', (0, 0), (-1, -1), 8),
        ]))
        elements.append(table)

        # Reasoning
        if outcome.get('reasoning'):
            elements.append(Spacer(1, 0.15*inch))
            elements.append(Paragraph("<b>Decision Reasoning:</b>", self.subsection_style))
            elements.append(Paragraph(outcome['reasoning'], self.body_style))

        # Next steps
        if outcome.get('next_steps'):
            elements.append(Spacer(1, 0.15*inch))
            elements.append(Paragraph("<b>Next Steps:</b>", self.subsection_style))
            elements.append(Paragraph(outcome['next_steps'], self.body_style))

        return elements

    def _render_footer(self, data: Dict) -> List:
        """Render PDF footer with confidentiality notice."""
        elements = []

        elements.append(HRFlowable(width="100%", thickness=1, color=colors.HexColor('#cccccc')))
        elements.append(Spacer(1, 0.1*inch))

        footer_text = self.tenant_config.get(
            'footer_text',
            "This assessment report is confidential and proprietary. "
            "Unauthorized distribution or reproduction is strictly prohibited."
        )
        elements.append(Paragraph(footer_text, self.metadata_style))

        report_id = data.get('report_id', 'N/A')
        elements.append(Paragraph(f"Report ID: {report_id}", self.metadata_style))

        return elements

    def _get_score_status(self, score: float) -> str:
        """Get status indicator for score."""
        if score >= 80:
            return 'Excellent'
        elif score >= 70:
            return 'Good'
        elif score >= 60:
            return 'Average'
        else:
            return 'Below Average'

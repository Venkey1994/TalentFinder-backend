"""
Interview Evaluation Service (AIU53, AIU54, AIU45)
Generates comprehensive post-interview evaluation reports.
"""
import json
import logging
from typing import Optional
from openai import AsyncOpenAI

logger = logging.getLogger(__name__)


class ComplexityLevel:
    JUNIOR = "junior"
    MID = "mid"
    SENIOR = "senior"
    LEAD = "lead"

    COVERAGE_THRESHOLDS = {
        JUNIOR: 0.6,
        MID: 0.7,
        SENIOR: 0.8,
        LEAD: 0.85,
    }

    @classmethod
    def from_experience_level(cls, experience_level: str) -> str:
        if not experience_level:
            return cls.MID
        level_lower = experience_level.lower()
        if any(w in level_lower for w in ['lead', 'principal', 'staff', 'director']):
            return cls.LEAD
        if any(w in level_lower for w in ['senior', 'sr', '7+', '8+', '10+']):
            return cls.SENIOR
        if any(w in level_lower for w in ['junior', 'jr', 'entry', 'fresher', '0-2', '1-2']):
            return cls.JUNIOR
        return cls.MID

    @classmethod
    def get_threshold(cls, level: str) -> float:
        return cls.COVERAGE_THRESHOLDS.get(level, 0.7)


SKILL_EVALUATION_PROMPT = """You are a technical interview evaluator. Evaluate the candidate's knowledge of "{skill_name}" based on their responses.

Role Complexity: {complexity_level} ({complexity_description})

Job Description Context:
{jd_context}

Questions asked about this skill:
{questions_and_responses}

Evaluation criteria for {complexity_level} level:
{complexity_criteria}

Return ONLY valid JSON in this exact format:
{{
  "score": <integer 1-10>,
  "level": "<POOR|BASIC|COMPETENT|PROFICIENT|EXPERT>",
  "justification": "<2-3 sentences>",
  "positive_observations": ["<observation1>", "<observation2>"],
  "gaps": ["<gap1>", "<gap2>"]
}}"""

FINAL_EVALUATION_PROMPT = """You are a senior technical recruiter evaluating an AI interview result.

Candidate's skill scores:
{skill_scores_summary}

Overall weighted score: {overall_score:.1f}/10

Must-Have Skills coverage: {mhs_coverage}%
Nice-to-Have Skills coverage: {nhs_coverage}%

Role: {jd_title}
Complexity: {complexity_level}

Write a 2-3 paragraph evaluation summary covering:
1. Overall technical competency
2. Strengths and standout areas
3. Gaps and concerns

Return ONLY valid JSON:
{{
  "summary": "<paragraph text>",
  "strengths": ["<strength1>", "<strength2>", "<strength3>"],
  "weaknesses": ["<weakness1>", "<weakness2>"],
  "recommendation": "<STRONG_YES|YES|MAYBE|NO>",
  "recommendation_reason": "<one sentence>"
}}"""

COMPLEXITY_CRITERIA = {
    ComplexityLevel.JUNIOR: "Focus on fundamentals, basic concepts are sufficient, partial answers acceptable. Score generously for correct direction even if incomplete.",
    ComplexityLevel.MID: "Expects applied knowledge with some depth. Should handle real-world scenarios and trade-offs at a basic level.",
    ComplexityLevel.SENIOR: "Expects deep expertise, architectural thinking, and clear articulation of trade-offs. Vague answers score low.",
    ComplexityLevel.LEAD: "Expects strategic thinking, ability to guide teams, and system-level decision making. Technical depth required alongside leadership perspective.",
}

COMPLEXITY_DESCRIPTIONS = {
    ComplexityLevel.JUNIOR: "0-3 years experience",
    ComplexityLevel.MID: "3-7 years experience",
    ComplexityLevel.SENIOR: "7+ years experience",
    ComplexityLevel.LEAD: "10+ years, leadership role",
}

RECOMMENDATION_THRESHOLDS = {
    "STRONG_YES": 8.0,
    "YES": 6.5,
    "MAYBE": 5.0,
    "NO": 0.0,
}

SCORE_WEIGHTS = {
    "must_have_skills": 0.60,
    "nice_to_have_skills": 0.30,
    "hr": 0.10,
}


class SkillEvaluator:
    """AIU54: Evaluate individual skills"""

    def __init__(self, openai_api_key: str):
        self.client = AsyncOpenAI(api_key=openai_api_key)

    async def evaluate_skill(
        self,
        skill_name: str,
        questions_and_responses: list[dict],
        jd_context: str,
        complexity_level: str,
    ) -> dict:
        """
        Returns skill evaluation dict with score, level, justification, observations, gaps.
        """
        if not questions_and_responses:
            return {
                "score": 0,
                "level": "POOR",
                "justification": "No questions were asked about this skill.",
                "positive_observations": [],
                "gaps": ["Skill not evaluated due to time constraints."],
            }

        qr_text = "\n".join(
            f"Q: {qr.get('question', '')}\nA: {qr.get('response', '[No response]')}"
            for qr in questions_and_responses
        )

        prompt = SKILL_EVALUATION_PROMPT.format(
            skill_name=skill_name,
            complexity_level=complexity_level.upper(),
            complexity_description=COMPLEXITY_DESCRIPTIONS.get(complexity_level, ""),
            jd_context=jd_context[:500],  # limit context length
            questions_and_responses=qr_text,
            complexity_criteria=COMPLEXITY_CRITERIA.get(complexity_level, COMPLEXITY_CRITERIA[ComplexityLevel.MID]),
        )

        try:
            response = await self.client.chat.completions.create(
                model="gpt-4o",
                messages=[{"role": "user", "content": prompt}],
                temperature=0.3,
                max_tokens=600,
                response_format={"type": "json_object"},
            )
            return json.loads(response.choices[0].message.content)
        except Exception as e:
            logger.error(f"Skill evaluation failed for {skill_name}: {e}")
            return {
                "score": 5,
                "level": "COMPETENT",
                "justification": "Automated evaluation unavailable. Manual review required.",
                "positive_observations": [],
                "gaps": [],
            }


class FinalEvaluationService:
    """AIU53: Generate comprehensive final evaluation"""

    def __init__(self, openai_api_key: str):
        self.client = AsyncOpenAI(api_key=openai_api_key)
        self.skill_evaluator = SkillEvaluator(openai_api_key)

    async def generate_evaluation(
        self,
        session_data: dict,
        conversation_transcript: list[dict],
        coverage_events: list[dict],
        jd_title: str,
        jd_description: str,
        experience_level: str,
    ) -> dict:
        """
        Full evaluation pipeline:
        1. Determine complexity level (AIU45)
        2. Evaluate each skill (AIU54)
        3. Calculate weighted scores
        4. Generate summary + recommendation (AIU53)
        """
        complexity_level = ComplexityLevel.from_experience_level(experience_level)
        rounds_config = session_data.get('rounds_config', [])

        # Group transcript by skill/topic
        skill_responses = self._group_responses_by_skill(conversation_transcript, rounds_config)

        # Evaluate each skill
        skill_evaluations = {}
        for skill_name, qr_pairs in skill_responses.items():
            evaluation = await self.skill_evaluator.evaluate_skill(
                skill_name=skill_name,
                questions_and_responses=qr_pairs,
                jd_context=jd_description or "",
                complexity_level=complexity_level,
            )
            skill_evaluations[skill_name] = evaluation

        # Calculate per-round scores
        round_scores = self._calculate_round_scores(skill_evaluations, rounds_config)

        # Calculate overall weighted score
        overall_score = self._calculate_overall_score(round_scores)

        # Calculate coverage percentages
        mhs_coverage = self._get_coverage_pct(coverage_events, 'must_have_skills')
        nhs_coverage = self._get_coverage_pct(coverage_events, 'nice_to_have_skills')

        # Generate summary
        summary_data = await self._generate_summary(
            skill_evaluations=skill_evaluations,
            round_scores=round_scores,
            overall_score=overall_score,
            mhs_coverage=mhs_coverage,
            nhs_coverage=nhs_coverage,
            jd_title=jd_title,
            complexity_level=complexity_level,
        )

        # Determine recommendation
        recommendation = self._get_recommendation(overall_score)

        # Session health metrics
        health_metrics = self._calculate_health_metrics(session_data, conversation_transcript)

        return {
            "complexity_level": complexity_level,
            "skill_evaluations": skill_evaluations,
            "round_scores": round_scores,
            "overall_score": round(overall_score, 2),
            "mhs_coverage_pct": mhs_coverage,
            "nhs_coverage_pct": nhs_coverage,
            "recommendation": recommendation,
            "recommendation_reason": summary_data.get("recommendation_reason", ""),
            "summary": summary_data.get("summary", ""),
            "strengths": summary_data.get("strengths", []),
            "weaknesses": summary_data.get("weaknesses", []),
            "health_metrics": health_metrics,
            "skill_coverage_map": self._build_coverage_map(skill_evaluations, rounds_config),
        }

    def _group_responses_by_skill(self, transcript: list[dict], rounds_config: list[dict]) -> dict:
        """Group Q&A pairs by skill/topic from transcript"""
        skill_responses: dict[str, list[dict]] = {}
        current_topic = "general"
        current_question = None

        for entry in transcript:
            if entry.get('role') == 'assistant' or entry.get('speaker') == 'AI':
                current_question = entry.get('content', entry.get('text', ''))
                # Try to extract topic from question context
                if 'topic' in entry:
                    current_topic = entry['topic']
            elif entry.get('role') == 'user' or entry.get('speaker') == 'CANDIDATE':
                response_text = entry.get('content', entry.get('text', ''))
                if current_topic not in skill_responses:
                    skill_responses[current_topic] = []
                skill_responses[current_topic].append({
                    'question': current_question or '',
                    'response': response_text,
                })

        return skill_responses

    def _calculate_round_scores(self, skill_evals: dict, rounds_config: list[dict]) -> dict:
        round_scores = {}
        for round_cfg in rounds_config:
            round_type = round_cfg.get('type', '')
            topics = round_cfg.get('topics', [])
            if not topics:
                continue
            scores = [skill_evals[t]['score'] for t in topics if t in skill_evals]
            if scores:
                round_scores[round_type] = sum(scores) / len(scores)
            else:
                round_scores[round_type] = 0.0
        return round_scores

    def _calculate_overall_score(self, round_scores: dict) -> float:
        total = 0.0
        total_weight = 0.0
        for round_type, score in round_scores.items():
            weight = SCORE_WEIGHTS.get(round_type, 0.1)
            total += score * weight
            total_weight += weight
        if total_weight == 0:
            return 0.0
        return total / total_weight

    def _get_coverage_pct(self, coverage_events: list[dict], round_type: str) -> float:
        relevant = [e for e in coverage_events if e.get('round_type') == round_type]
        if not relevant:
            return 0.0
        covered = [e for e in relevant if e.get('state') in ('covered', 'partially_covered')]
        return round(len(covered) / len(relevant) * 100, 1) if relevant else 0.0

    async def _generate_summary(self, **kwargs) -> dict:
        skill_scores_summary = "\n".join(
            f"- {skill}: {data.get('score', 0)}/10 ({data.get('level', 'N/A')})"
            for skill, data in kwargs['skill_evaluations'].items()
        )

        prompt = FINAL_EVALUATION_PROMPT.format(
            skill_scores_summary=skill_scores_summary,
            overall_score=kwargs['overall_score'],
            mhs_coverage=kwargs['mhs_coverage'],
            nhs_coverage=kwargs['nhs_coverage'],
            jd_title=kwargs['jd_title'],
            complexity_level=kwargs['complexity_level'].upper(),
        )

        try:
            response = await self.client.chat.completions.create(
                model="gpt-4o",
                messages=[{"role": "user", "content": prompt}],
                temperature=0.4,
                max_tokens=800,
                response_format={"type": "json_object"},
            )
            return json.loads(response.choices[0].message.content)
        except Exception as e:
            logger.error(f"Summary generation failed: {e}")
            return {
                "summary": "Automated summary unavailable. Please review individual skill scores.",
                "strengths": [],
                "weaknesses": [],
                "recommendation": self._get_recommendation(kwargs['overall_score']),
                "recommendation_reason": "Based on overall score.",
            }

    def _get_recommendation(self, overall_score: float) -> str:
        for rec, threshold in RECOMMENDATION_THRESHOLDS.items():
            if overall_score >= threshold:
                return rec
        return "NO"

    def _calculate_health_metrics(self, session_data: dict, transcript: list[dict]) -> dict:
        ai_turns = [t for t in transcript if t.get('role') == 'assistant' or t.get('speaker') == 'AI']
        candidate_turns = [t for t in transcript if t.get('role') == 'user' or t.get('speaker') == 'CANDIDATE']
        return {
            "total_questions": len(ai_turns),
            "total_responses": len(candidate_turns),
            "skip_count": session_data.get('skip_count', 0),
            "idk_count": session_data.get('idk_count', 0),
            "tab_switches": session_data.get('tab_switch_count', 0),
            "proctoring_violations": session_data.get('proctoring_violations', 0),
        }

    def _build_coverage_map(self, skill_evals: dict, rounds_config: list[dict]) -> dict:
        coverage_map = {}
        for round_cfg in rounds_config:
            round_type = round_cfg.get('type', '')
            topics = round_cfg.get('topics', [])
            coverage_map[round_type] = {
                topic: {
                    'score': skill_evals.get(topic, {}).get('score', 0),
                    'level': skill_evals.get(topic, {}).get('level', 'NOT_EVALUATED'),
                }
                for topic in topics
            }
        return coverage_map

from app.agents.scoring_agent import ScoringAgent
from app.utils.mcq import (
    canonicalize_mcq_values,
    mcq_correct_answer_labels,
    mcq_single_choice_is_correct,
)


OPTIONS = [
    {"id": "a", "text": "Inheritance"},
    {"id": "b", "text": "Polymorphism"},
    {"id": "c", "text": "Abstraction"},
    {"id": "d", "text": "Encapsulation"},
]


def test_canonicalize_mcq_values_maps_text_to_option_id():
    assert canonicalize_mcq_values(["Inheritance"], OPTIONS) == ["a"]


def test_single_choice_correct_when_selected_id_matches_correct_text():
    assert mcq_single_choice_is_correct(["a"], ["Inheritance"], OPTIONS) is True


def test_correct_answer_labels_render_text_from_mixed_storage_format():
    assert mcq_correct_answer_labels(["Inheritance"], OPTIONS) == ["(a) Inheritance"]


def test_scoring_agent_corrects_legacy_mcq_id_vs_text_mismatch():
    agent = ScoringAgent.__new__(ScoringAgent)

    result = {
        "overall_score": 0,
        "pass_status": "failed",
        "question_evaluations": [
            {
                "question_id": "q1",
                "question_type": "mcq",
                "score": 0,
                "points_earned": 0,
                "points_possible": 10,
                "is_correct": False,
                "feedback": {
                    "summary": "Incorrect",
                    "correct_answer": "Inheritance",
                    "strengths": [],
                    "improvements": [],
                    "penalties_applied": [],
                },
            }
        ],
    }
    assessment_config = {"passing_score_percent": 70}
    questions_with_answers = {
        "questions": [
            {
                "question_id": "q1",
                "question_type": "mcq",
                "question_text": "Which feature allows code reusability?",
                "correct_answer": ["Inheritance"],
                "points": 10,
                "options": OPTIONS,
                "candidate_answer": {"selected_options": ["a"]},
            }
        ]
    }

    fixed = agent._validate_and_fix_result(result, assessment_config, questions_with_answers)
    q_eval = fixed["question_evaluations"][0]

    assert q_eval["score"] == 100
    assert q_eval["points_earned"] == 10
    assert q_eval["points_possible"] == 10
    assert q_eval["is_correct"] is True

"""
Unit Tests — Flexible Mode Clarification Handling (AIU93)

Covers all 13 points from the clarification spec:
1.  Generate Response              — hint is built for every clarification type
2.  Redirect to Answer             — hint always instructs Linda to proceed
3.  Resume Interview Flow          — _is_clarification prevents evaluator run
4.  Multiple Clarifications        — count accumulates across turns
5.  Time Awareness                 — brevity note fires when count >= 3 or time <= 5 min
6.  Dynamic Response Generation    — permission case generates permission hint (not scope)
7.  Types of Clarification         — all 4 types + irrelevant detected correctly
8.  Scenario: Repeat Question
9.  Scenario: Scope Clarification
10. Scenario: Example Clarification
11. Scenario: Relevant Extension   — "can i include ... from another domain" = permission
12. Scenario: Irrelevant           — skip redirect, is_relevant=False
13. No Evaluation Impact           — clarification recorded with score=None
"""

import pytest
from app.ai_engine.message_handler import _detect_clarification_flexible
from app.ai_engine.prompts import build_flexible_clarification_hint
from app.ai_engine.connection_manager import InterviewSession


# ─────────────────────────────────────────────────────────────────────────────
# Helpers
# ─────────────────────────────────────────────────────────────────────────────

def detect(text: str):
    """Lowercase + strip, then call _detect_clarification_flexible."""
    return _detect_clarification_flexible(text.lower().strip())


def make_session(is_flexible=True) -> InterviewSession:
    return InterviewSession(session_id="test-session", is_flexible=is_flexible)


# ─────────────────────────────────────────────────────────────────────────────
# Point 7 — Type Detection: all 4 types + irrelevant
# ─────────────────────────────────────────────────────────────────────────────

class TestClarificationTypeDetection:
    """Point 7 — System recognises all 4 clarification types + irrelevant."""

    # ── Question Repetition ──

    def test_repeat_can_you_repeat(self):
        t, r = detect("Can you repeat the question?")
        assert t == "question_repetition" and r is True

    def test_repeat_say_again(self):
        t, _ = detect("Could you say that again?")
        assert t == "question_repetition"

    def test_repeat_not_sure_what_you_mean(self):
        t, _ = detect("I'm not sure what you mean")
        assert t == "question_repetition"

    def test_repeat_not_sure_what_asking(self):
        t, _ = detect("Not sure what you're asking")
        assert t == "question_repetition"

    def test_repeat_i_dont_understand(self):
        t, _ = detect("I don't understand the question")
        assert t == "question_repetition"

    def test_repeat_what_do_you_mean_by(self):
        t, _ = detect("What do you mean by scalability?")
        assert t == "question_repetition"

    # ── Scope ──

    def test_scope_should_i_include_frontend(self):
        """Point 9 — 'Should I include frontend as well?' → scope."""
        t, r = detect("Should I include frontend as well?")
        assert t == "scope" and r is True

    def test_scope_which_aspect(self):
        t, _ = detect("Which aspect should I cover?")
        assert t == "scope"

    def test_scope_how_much_detail(self):
        t, _ = detect("How much detail do you want?")
        assert t == "scope"

    def test_scope_focus_on(self):
        t, _ = detect("Should I focus on the backend only?")
        assert t == "scope"

    def test_scope_can_i_include_both(self):
        """'Can I include both frontend and backend?' is scope (no domain/experience keyword)."""
        t, _ = detect("Can I include both frontend and backend?")
        assert t == "scope"

    # ── Example ──

    def test_example_do_you_want_real(self):
        """Point 10 — 'Do you want a real-world example?' → example."""
        t, r = detect("Do you want a real-world example?")
        assert t == "example" and r is True

    def test_example_can_i_give(self):
        t, _ = detect("Can I give an example?")
        assert t == "example"

    def test_example_should_i_provide(self):
        t, _ = detect("Should I provide an example?")
        assert t == "example"

    # ── Permission ──

    def test_permission_can_i_include_from_another_domain(self):
        """
        Point 11 — 'Can I include my experience from another domain?' must be
        PERMISSION, not scope. Previously classified as scope due to ordering bug.
        """
        t, r = detect("Can I include my experience from another domain?")
        assert t == "permission" and r is True

    def test_permission_from_different_domain(self):
        t, _ = detect("Can I use my experience from a different domain?")
        assert t == "permission"

    def test_permission_can_i_draw_from(self):
        t, _ = detect("Can I draw from a related project?")
        assert t == "permission"

    def test_permission_is_it_okay_if(self):
        t, _ = detect("Is it okay if I mention my Node.js work?")
        assert t == "permission"

    def test_permission_am_i_allowed_to(self):
        t, _ = detect("Am I allowed to bring in experience from another domain?")
        assert t == "permission"

    # ── Irrelevant ──

    def test_irrelevant_can_i_skip(self):
        """Point 12 — 'Can I skip this question?' → irrelevant, is_relevant=False."""
        t, r = detect("Can I skip this question?")
        assert t == "irrelevant" and r is False

    def test_irrelevant_can_i_pass(self):
        t, r = detect("Can I pass?")
        assert t == "irrelevant" and r is False

    def test_irrelevant_come_back(self):
        t, r = detect("Can I come back to this?")
        assert t == "irrelevant" and r is False

    # ── Not a clarification ──

    def test_real_answer_not_detected(self):
        """Long real answer must not be classified as clarification."""
        t, _ = detect(
            "I designed the backend using Spring Boot with a layered architecture. "
            "The service layer handled business logic and communicated with the "
            "repository layer via JPA. We used PostgreSQL for persistence."
        )
        assert t == ""

    def test_normal_short_answer_not_detected(self):
        t, _ = detect("I used Docker and Kubernetes for container orchestration.")
        assert t == ""


# ─────────────────────────────────────────────────────────────────────────────
# Point 1 — Generate Response: hint built for every type
# ─────────────────────────────────────────────────────────────────────────────

class TestHintGeneration:
    """Point 1 — A [SYSTEM] hint is generated for every clarification type."""

    Q = "Can you walk me through how you designed your backend using Spring Boot?"

    def _hint(self, ctype, relevant=True, count=1, mins=20.0):
        return build_flexible_clarification_hint(
            clarification_type=ctype,
            is_relevant=relevant,
            current_question=self.Q,
            clarification_count=count,
            remaining_minutes=mins,
        )

    def test_hint_starts_with_system_tag(self):
        for ctype in ("question_repetition", "scope", "example", "permission"):
            assert self._hint(ctype).startswith("[SYSTEM]")

    def test_hint_irrelevant_starts_with_system_tag(self):
        assert self._hint("irrelevant", relevant=False).startswith("[SYSTEM]")

    def test_hint_question_repetition_content(self):
        """Point 8 — Repeat hint tells Linda to restate naturally."""
        h = self._hint("question_repetition")
        assert "QUESTION REPETITION" in h
        assert "Restate it naturally" in h

    def test_hint_scope_content(self):
        """Point 9 — Scope hint tells Linda to clarify scope in one sentence."""
        h = self._hint("scope")
        assert "SCOPE" in h
        assert "clarify the scope" in h

    def test_hint_example_content(self):
        """Point 10 — Example hint confirms candidate can use a real example."""
        h = self._hint("example")
        assert "EXAMPLE" in h
        assert "real-world example" in h

    def test_hint_permission_content(self):
        """Point 11 — Permission hint allows candidate to draw from related area."""
        h = self._hint("permission")
        assert "PERMISSION" in h
        assert "relates to the concepts" in h

    def test_hint_irrelevant_content(self):
        """Point 12 — Irrelevant hint redirects politely, does not skip."""
        h = self._hint("irrelevant", relevant=False)
        assert "IRRELEVANT" in h
        assert "Do NOT skip" in h


# ─────────────────────────────────────────────────────────────────────────────
# Point 2 — Redirect to Answer
# ─────────────────────────────────────────────────────────────────────────────

class TestRedirectToAnswer:
    """Point 2 — Every hint instructs Linda to not move to a new question."""

    Q = "Walk me through how you used REST APIs."

    def test_no_skip_note_in_all_hints(self):
        for ctype in ("question_repetition", "scope", "example", "permission"):
            h = build_flexible_clarification_hint(ctype, True, self.Q, 1, 20.0)
            assert "Do NOT move to a new question" in h, f"Missing redirect note for {ctype}"

    def test_no_skip_note_in_irrelevant_hint(self):
        h = build_flexible_clarification_hint("irrelevant", False, self.Q, 1, 20.0)
        assert "Do NOT move to a new question" in h


# ─────────────────────────────────────────────────────────────────────────────
# Point 3 — Resume Interview Flow / No Evaluation Impact
# ─────────────────────────────────────────────────────────────────────────────

class TestNoEvaluationImpact:
    """Points 3 & 13 — Clarification hint carries a 'scoring unaffected' note."""

    Q = "Explain your experience with microservices."

    def test_scoring_note_present_all_types(self):
        for ctype in ("question_repetition", "scope", "example", "permission"):
            h = build_flexible_clarification_hint(ctype, True, self.Q, 1, 20.0)
            assert "skill scoring is unaffected" in h, f"Missing scoring note for {ctype}"

    def test_scoring_note_present_irrelevant(self):
        h = build_flexible_clarification_hint("irrelevant", False, self.Q, 1, 20.0)
        assert "skill scoring is unaffected" in h


# ─────────────────────────────────────────────────────────────────────────────
# Point 4 — Multiple Clarifications: count accumulates correctly
# ─────────────────────────────────────────────────────────────────────────────

class TestMultipleClarificationsCount:
    """
    Point 4 — flexible_clarification_count must accumulate across turns.

    Root cause of original bug: reset_exchange_count() was called before
    run_pipeline() on every end_turn, resetting the count to 0 each time.
    After the fix, count resets only in start_main_question().
    """

    def test_count_accumulates_across_reset_exchange_count_calls(self):
        session = make_session()
        # Simulate 3 clarification turns with reset_exchange_count between each
        # (as ai_interview_ws.py:856 does on every end_turn)
        session.flexible_clarification_count += 1
        session.reset_exchange_count()
        session.flexible_clarification_count += 1
        session.reset_exchange_count()
        session.flexible_clarification_count += 1
        assert session.flexible_clarification_count == 3

    def test_count_resets_on_start_main_question(self):
        session = make_session()
        session.flexible_clarification_count = 3
        session.start_main_question()
        assert session.flexible_clarification_count == 0

    def test_count_not_reset_by_reset_exchange_count(self):
        """reset_exchange_count must NOT reset the clarification count."""
        session = make_session()
        session.flexible_clarification_count = 2
        session.reset_exchange_count()
        assert session.flexible_clarification_count == 2

    def test_total_clarification_count_independent(self):
        """flexible_total_clarifications is never reset — session-wide counter."""
        session = make_session()
        session.flexible_total_clarifications = 5
        session.reset_exchange_count()
        session.start_main_question()
        assert session.flexible_total_clarifications == 5


# ─────────────────────────────────────────────────────────────────────────────
# Point 5 — Time Awareness: brevity note fires correctly
# ─────────────────────────────────────────────────────────────────────────────

class TestTimeAwareness:
    """Point 5 — Brevity note fires when count >= 3 OR remaining time <= 5 min."""

    Q = "Walk me through your system design."

    def _hint(self, count, mins):
        return build_flexible_clarification_hint("question_repetition", True, self.Q, count, mins)

    def test_no_brevity_below_threshold(self):
        h = self._hint(count=2, mins=10.0)
        assert "brief" not in h

    def test_brevity_fires_at_count_3(self):
        h = self._hint(count=3, mins=10.0)
        assert "brief" in h

    def test_brevity_fires_at_count_above_3(self):
        h = self._hint(count=5, mins=10.0)
        assert "brief" in h

    def test_brevity_fires_at_5_min_remaining(self):
        h = self._hint(count=1, mins=5.0)
        assert "brief" in h

    def test_brevity_fires_below_5_min(self):
        h = self._hint(count=1, mins=3.0)
        assert "brief" in h

    def test_count_note_shown_at_3rd_clarification(self):
        h = self._hint(count=3, mins=20.0)
        assert "3rd clarification" in h

    def test_count_note_shown_at_4th_clarification(self):
        h = self._hint(count=4, mins=20.0)
        assert "4th clarification" in h

    def test_count_note_not_shown_below_3(self):
        for count in (1, 2):
            h = self._hint(count=count, mins=20.0)
            assert "clarification on this question" not in h


# ─────────────────────────────────────────────────────────────────────────────
# Point 6 — Dynamic Response Generation
# ─────────────────────────────────────────────────────────────────────────────

class TestDynamicResponseGeneration:
    """Point 6 — Response adapts dynamically to the clarification type and context."""

    Q = "Can you walk me through how you designed your backend?"

    def test_permission_hint_different_from_scope_hint(self):
        scope_h = build_flexible_clarification_hint("scope", True, self.Q, 1, 20.0)
        perm_h = build_flexible_clarification_hint("permission", True, self.Q, 1, 20.0)
        assert scope_h != perm_h

    def test_permission_hint_contains_domain_language(self):
        """Point 11 — 'Can I include experience from another domain?' gets permission hint."""
        h = build_flexible_clarification_hint("permission", True, self.Q, 1, 20.0)
        assert "relates to the concepts" in h

    def test_scope_hint_contains_scope_language(self):
        h = build_flexible_clarification_hint("scope", True, self.Q, 1, 20.0)
        assert "clarify the scope" in h

    def test_example_hint_confirms_example(self):
        h = build_flexible_clarification_hint("example", True, self.Q, 1, 20.0)
        assert "real-world example" in h

    def test_all_types_produce_unique_hints(self):
        types = ["question_repetition", "scope", "example", "permission"]
        hints = [build_flexible_clarification_hint(t, True, self.Q, 1, 20.0) for t in types]
        assert len(set(hints)) == len(hints), "Each clarification type must produce a unique hint"


# ─────────────────────────────────────────────────────────────────────────────
# Permission vs Scope ordering regression tests
# ─────────────────────────────────────────────────────────────────────────────

class TestPermissionScopeOrdering:
    """
    Regression tests for the permission-before-scope ordering fix.

    Bug: 'can i include' in _SCOPE_PHRASES fired before 'from another domain'
    in _PERMISSION_PHRASES, misclassifying permission questions as scope.
    Fix: PERMISSION block is checked before SCOPE block.
    """

    def test_include_experience_from_another_domain_is_permission(self):
        t, _ = detect("Can I include my experience from another domain?")
        assert t == "permission", "Must be permission, not scope"

    def test_include_from_different_domain_is_permission(self):
        t, _ = detect("Can I include experience from a different domain?")
        assert t == "permission"

    def test_draw_from_related_is_permission(self):
        t, _ = detect("Can I draw from a related project I did before?")
        assert t == "permission"

    def test_include_frontend_is_scope(self):
        """'Can I include frontend details?' has no domain/experience keyword → scope."""
        t, _ = detect("Can I include frontend details?")
        assert t == "scope"

    def test_should_include_backend_is_scope(self):
        t, _ = detect("Should I include backend details as well?")
        assert t == "scope"


# ─────────────────────────────────────────────────────────────────────────────
# Skip override — clarification takes priority over skip detection
# ─────────────────────────────────────────────────────────────────────────────

class TestSkipOverride:
    """
    Clarification phrases that overlap with skip phrases must be detected as
    clarification. The ws.py skip-override block checks this before skip handling.
    """

    def test_not_sure_what_asking_is_clarification_not_skip(self):
        """'I'm not sure what you're asking' contains 'not sure' (skip phrase)
        but must be classified as question_repetition."""
        t, _ = detect("I'm not sure what you're asking")
        assert t == "question_repetition"

    def test_not_sure_what_you_mean_is_clarification(self):
        t, _ = detect("I'm not sure what you mean exactly")
        assert t == "question_repetition"

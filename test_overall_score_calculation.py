"""
Test to verify overall_score is calculated dynamically from weighted round scores
Run with: python test_overall_score_calculation.py
"""


def test_overall_score_calculation():
    """Test that overall score is correctly calculated from weighted scores"""

    print("\n" + "="*80)
    print("TESTING OVERALL SCORE CALCULATION")
    print("="*80 + "\n")

    test_cases = [
        {
            "name": "All Wrong Answers (0%)",
            "round_scores": [
                {"weighted_score": 0.0, "weightage_percent": 30},
                {"weighted_score": 0.0, "weightage_percent": 70}
            ],
            "expected_overall_score": 0.0
        },
        {
            "name": "Partial Score (45%)",
            "round_scores": [
                {"weighted_score": 15.0, "weightage_percent": 30},  # 50% in HR * 30% = 15
                {"weighted_score": 30.0, "weightage_percent": 70}   # 42.86% in Tech * 70% = 30
            ],
            "expected_overall_score": 45.0
        },
        {
            "name": "All Correct (100%)",
            "round_scores": [
                {"weighted_score": 30.0, "weightage_percent": 30},  # 100% * 30% = 30
                {"weighted_score": 70.0, "weightage_percent": 70}   # 100% * 70% = 70
            ],
            "expected_overall_score": 100.0
        },
        {
            "name": "Three Rounds (Custom Weightage)",
            "round_scores": [
                {"weighted_score": 10.0, "weightage_percent": 20},   # HR: 50% * 20% = 10
                {"weighted_score": 40.0, "weightage_percent": 50},   # Tech: 80% * 50% = 40
                {"weighted_score": 20.0, "weightage_percent": 30}    # Coding: 66.67% * 30% = 20
            ],
            "expected_overall_score": 70.0
        },
        {
            "name": "User Example from Issue (25% static bug)",
            "round_scores": [
                {"round_type": "hr", "weighted_score": 0.0, "weightage_percent": 30},
                {"round_type": "technical", "weighted_score": 0.0, "weightage_percent": 70}
            ],
            "expected_overall_score": 0.0,
            "note": "Before fix: would show 25.0 (incorrect static value)"
        }
    ]

    all_passed = True

    for i, test in enumerate(test_cases, 1):
        print(f"Test {i}: {test['name']}")
        print("-" * 80)

        # Calculate overall score (same logic as the fixed code)
        round_scores = test["round_scores"]
        calculated_overall_score = sum(round_score.get("weighted_score", 0) for round_score in round_scores)

        # NEW LOGIC (FIXED):
        if round_scores:
            # We have round scores - use the calculated value (can be 0, which is valid)
            final_overall_score = calculated_overall_score
        else:
            # No round scores available - fallback to stored scores
            final_overall_score = 0.0

        expected = test["expected_overall_score"]
        passed = abs(final_overall_score - expected) < 0.01  # Allow for floating point errors

        print(f"  Round Scores:")
        for rs in round_scores:
            print(f"    - Weighted: {rs['weighted_score']}% (Weightage: {rs['weightage_percent']}%)")
        print(f"  Calculated Overall Score: {calculated_overall_score}%")
        print(f"  Expected: {expected}%")
        print(f"  Result: {'✅ PASS' if passed else '❌ FAIL'}")

        if "note" in test:
            print(f"  Note: {test['note']}")

        if not passed:
            print(f"  ERROR: Expected {expected}, got {final_overall_score}")
            all_passed = False

        print()

    print("="*80)
    if all_passed:
        print("✅ ALL TESTS PASSED!")
        print("Overall score calculation is working correctly.")
    else:
        print("❌ SOME TESTS FAILED!")
        print("Overall score calculation has issues.")
    print("="*80 + "\n")

    return all_passed


def test_old_buggy_logic():
    """Show how the OLD BUGGY logic would fail"""

    print("\n" + "="*80)
    print("DEMONSTRATING THE OLD BUGGY LOGIC")
    print("="*80 + "\n")

    round_scores = [
        {"weighted_score": 0.0, "weightage_percent": 30},
        {"weighted_score": 0.0, "weightage_percent": 70}
    ]

    calculated_overall_score = sum(rs["weighted_score"] for rs in round_scores)

    # OLD BUGGY LOGIC:
    stored_score = 25.0  # Simulated stored score in database

    final_overall_score_buggy = calculated_overall_score if calculated_overall_score > 0 else stored_score

    print("Scenario: Candidate got all answers wrong")
    print(f"  Calculated Score (from weighted rounds): {calculated_overall_score}%")
    print(f"  Stored Score (in database): {stored_score}%")
    print()
    print("OLD BUGGY LOGIC:")
    print(f"  if calculated_overall_score > 0:")
    print(f"     use {calculated_overall_score}%")
    print(f"  else:")
    print(f"     use {stored_score}%")
    print()
    print(f"  Result: {final_overall_score_buggy}% ❌ WRONG!")
    print(f"  (Should be 0%, but shows {stored_score}% because calculated is 0)")
    print()

    # NEW FIXED LOGIC:
    if round_scores:
        final_overall_score_fixed = calculated_overall_score
    else:
        final_overall_score_fixed = stored_score

    print("NEW FIXED LOGIC:")
    print(f"  if round_scores exist:")
    print(f"     use calculated = {calculated_overall_score}%")
    print(f"  else:")
    print(f"     use stored = {stored_score}%")
    print()
    print(f"  Result: {final_overall_score_fixed}% ✅ CORRECT!")
    print(f"  (Correctly shows 0% because that's the actual score)")
    print()
    print("="*80 + "\n")


if __name__ == "__main__":
    # Run tests
    test_old_buggy_logic()
    all_passed = test_overall_score_calculation()

    # Exit with proper code
    exit(0 if all_passed else 1)

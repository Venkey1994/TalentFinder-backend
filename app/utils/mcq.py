from __future__ import annotations

from typing import Any, Iterable, List, Sequence


def canonicalize_mcq_values(values: Any, options: Sequence[dict] | None = None) -> List[str]:
    """
    Normalize MCQ selections/correct answers to canonical option ids when possible.
    """
    option_text_to_id = {}
    option_id_set = set()

    for opt in options or []:
        if not isinstance(opt, dict):
            continue
        opt_id = str(opt.get("id") or "").strip().lower()
        opt_text = str(opt.get("text") or "").strip().lower()
        if opt_id:
            option_id_set.add(opt_id)
        if opt_id and opt_text:
            option_text_to_id[opt_text] = opt_id

    raw_values: Iterable[Any]
    if values is None:
        raw_values = []
    elif isinstance(values, list):
        raw_values = values
    else:
        raw_values = [values]

    canonical: List[str] = []
    for value in raw_values:
        normalized = str(value or "").strip().lower()
        if not normalized:
            continue
        if normalized in option_id_set:
            canonical.append(normalized)
        elif normalized in option_text_to_id:
            canonical.append(option_text_to_id[normalized])
        else:
            canonical.append(normalized)
    return canonical


def mcq_single_choice_is_correct(
    selected_values: Any,
    correct_values: Any,
    options: Sequence[dict] | None = None,
) -> bool:
    selected = canonicalize_mcq_values(selected_values, options)
    correct = canonicalize_mcq_values(correct_values, options)
    return bool(selected and correct and selected[0] == correct[0])


def mcq_correct_answer_labels(
    correct_values: Any,
    options: Sequence[dict] | None = None,
) -> List[str]:
    canonical_ids = canonicalize_mcq_values(correct_values, options)
    labels: List[str] = []
    options_by_id = {
        str(opt.get("id") or "").strip().lower(): opt
        for opt in (options or [])
        if isinstance(opt, dict)
    }

    for option_id in canonical_ids:
        option = options_by_id.get(option_id)
        if option:
            labels.append(f"({option.get('id')}) {option.get('text', '')}")
        else:
            labels.append(option_id)
    return labels

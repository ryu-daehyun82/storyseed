from typing import List

STEP_ORDER: List[str] = ["UNDERSTANDING", "STORY", "VALIDATE", "ILLUSTRATION", "LAYOUT", "AUDIO", "PUBLISH"]
TERMINAL = {"DONE", "FAILED"}
MAX_STEP_ATTEMPTS = {
    "UNDERSTANDING": 2,
    "STORY": 2,
    "VALIDATE": 3,
    "ILLUSTRATION": 3,
    "LAYOUT": 2,
    "AUDIO": 2,
    "PUBLISH": 2,
}


def next_step(current: str) -> str:
    """Return the next step for a given status."""
    if current == "QUEUED":
        return "UNDERSTANDING"
    if current in STEP_ORDER:
        index = STEP_ORDER.index(current)
        if index < len(STEP_ORDER) - 1:
            return STEP_ORDER[index + 1]
        if current == "PUBLISH":
            return "DONE"
    raise ValueError(f"Unknown status: {current}")


def is_valid_transition(from_status: str, to_status: str) -> bool:
    """Check if a transition is valid."""
    if from_status == "QUEUED" and to_status == "UNDERSTANDING":
        return True
    if from_status in STEP_ORDER:
        if to_status == "FAILED":
            return True
        expected_next = next_step(from_status)
        if to_status == expected_next:
            return True
    if from_status == "PUBLISH" and to_status == "DONE":
        return True
    return False

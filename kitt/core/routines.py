from __future__ import annotations

from kitt.core.windows import fold

ROUTINE_ACTIONS = frozenset({"routine_save", "routine_run", "routine_delete", "routine_list"})
MAX_STEPS = 12


def routine_key(name: str) -> str:
    return " ".join(fold(name).split())


def parse_routine(arg: str) -> tuple[str, list[list[str]]]:
    name, sep, body = arg.partition(":")
    if not sep:
        raise ValueError("format")
    steps: list[list[str]] = []
    for chunk in body.split(";"):
        chunk = chunk.strip()
        if not chunk:
            continue
        action, _, value = chunk.partition(" ")
        steps.append([action.strip().lower(), value.strip()])
    key = routine_key(name)
    if not key or not steps or len(steps) > MAX_STEPS:
        raise ValueError("empty")
    return key, steps


def format_steps(steps: list[list[str]]) -> str:
    return "; ".join(f"{a} {v}".strip() for a, v in steps)

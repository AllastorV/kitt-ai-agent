from __future__ import annotations

import re

from kitt.core.windows import fold

ROUTINE_ACTIONS = frozenset({"routine_save", "routine_run", "routine_delete", "routine_list"})
FLOW_ACTIONS = frozenset({"wait", "wait_for", "expect"})
MAX_STEPS = 12
_ALIASES = {
    "bekle": "wait",
    "kontrol": "expect",
    "beklegor": "wait_for",
    "bekle_gorunce": "wait_for",
    "gorunce": "wait_for",
    "wait-for": "wait_for",
}
_VAR = re.compile(r"\{\{\s*([a-zA-Z0-9_çğıöşüÇĞİÖŞÜ]+)\s*\}\}")


def routine_key(name: str) -> str:
    return " ".join(fold(name).split())


def step_action(word: str) -> str:
    word = word.strip().lower()
    return _ALIASES.get(fold(word), word)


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
        steps.append([step_action(action), value.strip()])
    key = routine_key(name)
    if not key or not steps or len(steps) > MAX_STEPS:
        raise ValueError("empty")
    return key, steps


def format_steps(steps: list[list[str]]) -> str:
    return "; ".join(f"{a} {v}".strip() for a, v in steps)


def var_key(name: str) -> str:
    return fold(name).strip()


def routine_vars(steps: list[list[str]]) -> list[str]:
    seen: list[str] = []
    for _, value in steps:
        for name in _VAR.findall(value):
            key = var_key(name)
            if key not in seen:
                seen.append(key)
    return seen


def split_run_arg(arg: str) -> tuple[str, dict[str, str] | str]:
    name, sep, rest = (arg or "").partition(":")
    if not sep:
        return name.strip(), {}
    rest = rest.strip()
    if "=" not in rest:
        return name.strip(), rest
    values: dict[str, str] = {}
    for chunk in rest.split(";"):
        key, eq, value = chunk.partition("=")
        if eq and key.strip():
            values[var_key(key)] = value.strip()
    return name.strip(), values


def fill_steps(steps: list[list[str]], values: dict[str, str] | str) -> list[list[str]]:
    names = routine_vars(steps)
    if isinstance(values, str):
        if len(names) != 1:
            raise KeyError(names[0] if names else "?")
        values = {names[0]: values}
    missing = [n for n in names if not values.get(n)]
    if missing:
        raise KeyError(missing[0])
    return [[a, _VAR.sub(lambda m: values[var_key(m.group(1))], v)] for a, v in steps]

# bigbrain/router.py

import re

BROWSER_PATTERNS = (
    r"\b(search|browse)\s+(the\s+)?(web|internet|online)\b",
    r"\blook\s+up\b",
    r"\bfind\s+(this\s+)?online\b",
    r"\b(open|visit|check)\s+(https?://|www\.)",
    r"\b(latest|current|recent)\s+(news|price|prices|weather|version|release)\b",
    r"\b(news|weather|price|prices)\s+(today|right now)\b",
)

INTERPRETER_PATTERNS = (
    r"^\s*(run|execute)\b",
    r"^\s*(open|launch|start)\s+(the\s+)?(app|application|program|notepad|terminal)\b",
    r"\b(run|execute)\b.*\b(command|powershell|terminal|script)\b",
    r"\b(on this (computer|machine|pc)|locally on (my|this) (computer|machine|pc))\b",
    r"^\s*(show|list)\b.*\b(files|folders|directory|directories)\b",
    r"\b(check|show|tell me)\b.*\b(python|node|npm|git)\s+version\b",
    r"^\s*(install|uninstall)\b",
    r"\b(current|working)\s+(folder|directory)\b",
)

CODING_PATTERNS = (
    r"\b(write|create|build|debug|fix|review|refactor|explain)\b.*\b(code|function|class|api|script|program|bug)\b",
    r"\b(unit test|integration test|stack trace|compiler error|syntax error)\b",
)


def _matches_any(patterns, text: str):
    return any(re.search(pattern, text, flags=re.IGNORECASE) for pattern in patterns)


def _deterministic_route(user_input: str):
    normalized = " ".join(user_input.split())

    if re.search(r"https?://|\bwww\.", normalized, flags=re.IGNORECASE):
        return "browser"

    if _matches_any(BROWSER_PATTERNS, normalized):
        return "browser"

    if _matches_any(INTERPRETER_PATTERNS, normalized):
        return "interpreter"

    if _matches_any(CODING_PATTERNS, normalized):
        return "coding"

    return None


def route_request(user_input: str):
    return _deterministic_route(user_input) or "reasoning"

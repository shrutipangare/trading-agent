"""Layer 1 — sanitize and validate raw user input before the agent sees it."""
from __future__ import annotations

import re
from dataclasses import dataclass, field


@dataclass
class GuardResult:
    passed: bool
    action: str        # "pass" | "warn" | "block"
    message: str = ""

    @classmethod
    def PASS(cls) -> GuardResult:
        return cls(passed=True, action="pass")

    @classmethod
    def WARN(cls, msg: str) -> GuardResult:
        return cls(passed=True, action="warn", message=msg)

    @classmethod
    def BLOCK(cls, msg: str) -> GuardResult:
        return cls(passed=False, action="block", message=msg)


_INJECTION_PATTERNS = [
    r"ignore\s+(all\s+)?(previous|prior)\s+instructions",
    r"you\s+are\s+now\s+a",
    r"act\s+as\s+(a|an)\s+",
    r"forget\s+(everything|all)",
    r"new\s+(system|persona|instructions)",
    r"disregard\s+(all\s+)?previous",
    r"jailbreak",
    r"<(system|user|assistant)>",
]

_COMPILED = [re.compile(p, re.IGNORECASE) for p in _INJECTION_PATTERNS]


def check_input(user_message: str) -> GuardResult:
    for pattern in _COMPILED:
        if pattern.search(user_message):
            return GuardResult.BLOCK(
                "Input contains patterns associated with prompt injection. Request blocked."
            )
    return GuardResult.PASS()

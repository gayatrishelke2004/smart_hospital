"""Rule-based emergency red-flag detection (section 5.3).

Runs BEFORE and IN ADDITION TO the model. A match escalates to a nurse immediately and
shows emergency guidance. Rules are deliberately broad: a false alarm costs a nurse's
minute; a missed emergency can cost a life.
"""
from __future__ import annotations

import re
from dataclasses import dataclass

EMERGENCY_GUIDANCE = (
    "This may be an emergency. A nurse has been alerted and will see you now. "
    "If you are not in the hospital, call your local emergency number (112 in India) or go to the nearest emergency department."
)

_RULES: list[tuple[str, list[str]]] = [
    ("chest_pain", [r"\b(severe|crushing|heavy|tight|squeezing|sharp)\b.{0,30}\bchest\b", r"\bchest (pain|pressure|tightness)\b.{0,40}\b(arm|jaw|neck|sweat|sweating|breath)\b",
                    r"\bheart attack\b", r"\bchest pain\b.{0,20}\b(severe|worst|crushing)\b"]),
    ("breathing", [r"\b(can'?t|cannot|unable to|struggling to|difficulty|hard to|trouble)\s+(breathe|breathing)\b", r"\bshort(ness)? of breath\b.{0,30}\b(severe|rest|worse|sudden)\b",
                   r"\b(severe|sudden) (shortness of breath|breathlessness|breathing difficulty)\b", r"\bgasping\b", r"\b(lips|face) (turning )?(blue|grey)\b", r"\bchoking\b"]),
    ("stroke", [r"\bface (is )?(droop|drooping|dropping)\b", r"\b(droop|drooping)\b.{0,20}\bface\b", r"\bslurred speech\b", r"\b(sudden )?(weakness|numbness)\b.{0,30}\b(one side|arm|leg|face)\b",
                r"\bcan'?t (lift|move) (my|his|her|their)? ?(arm|leg)\b", r"\bstroke\b", r"\bsudden (confusion|loss of vision|trouble speaking)\b"]),
    ("unconscious", [r"\b(unconscious|unresponsive|passed out|fainted|collapsed|not waking|won'?t wake)\b"]),
    ("seizure", [r"\b(seizures?|convulsions?|convulsing|fitting|fits)\b"]),
    ("bleeding", [r"\b(heavy|severe|uncontrolled|won'?t stop|profuse)\b.{0,20}\bbleed(ing)?\b", r"\bbleeding\b.{0,20}\b(heavily|a lot|won'?t stop)\b",
                  r"\b(vomiting|coughing) (up )?blood\b"]),
    ("anaphylaxis", [r"\b(throat|tongue|lips?|face)\b.{0,20}\bswell(ing|ed)?\b", r"\bswell(ing|ed)\b.{0,20}\b(throat|tongue|lips?)\b", r"\banaphyla\w*"]),
    ("poisoning", [r"\b(overdose|poison(ing|ed)?|swallowed (bleach|pills|chemicals))\b", r"\btook too many (pills|tablets)\b"]),
    ("self_harm", [r"\b(suicid\w*|kill (myself|himself|herself)|end my life|self[- ]harm|hurt myself)\b"]),
    ("severe_burn", [r"\b(severe|large|deep) burns?\b", r"\bburn(ed|t)?\b.{0,20}\b(face|large area|blister(ing)? all over)\b"]),
    ("infant_fever", [r"\b(baby|infant|newborn|\d{1,2} ?(week|month)s?[- ]old)\b.{0,40}\b(fever|temperature)\b", r"\bfever\b.{0,40}\b(baby|infant|newborn)\b.{0,40}\b(floppy|lethargic|not feeding|drowsy)\b"]),
    ("head_injury", [r"\bhead (injury|trauma)\b.{0,40}\b(vomit\w*|confus\w*|sleepy|drowsy|unconscious)"]),
]
_COMPILED = [(name, [re.compile(p, re.IGNORECASE) for p in pats]) for name, pats in _RULES]

# vital-sign thresholds (triage protocol)
VITAL_RULES = [
    ("spo2_low", "spo2", lambda v: v < 90),
    ("sbp_low", "bp_sys", lambda v: v < 90),
    ("pulse_high", "pulse", lambda v: v > 130),
    ("pulse_low", "pulse", lambda v: v < 40),
    ("resp_high", "resp_rate", lambda v: v > 30),
    ("temp_very_high", "temp_c", lambda v: v > 40),
]


@dataclass
class RedFlagResult:
    matched: bool
    rules: list[str]

    @property
    def guidance(self) -> str:
        return EMERGENCY_GUIDANCE


_NEGATION = re.compile(r"\b(no|not|without|denies|never)\b[^.]{0,25}$", re.IGNORECASE)


def check_text(text: str) -> RedFlagResult:
    rules: list[str] = []
    for name, patterns in _COMPILED:
        for p in patterns:
            m = p.search(text or "")
            if m:
                prefix = text[max(0, m.start() - 30):m.start()]
                # "no chest pain" is not a red flag; but keep matching other patterns
                if _NEGATION.search(prefix) and name not in ("self_harm",):
                    continue
                rules.append(name)
                break
    return RedFlagResult(bool(rules), rules)


def check_vitals(vitals: dict | None) -> RedFlagResult:
    rules = []
    for name, key, fn in VITAL_RULES:
        v = (vitals or {}).get(key)
        if v is not None and fn(float(v)):
            rules.append(name)
    return RedFlagResult(bool(rules), rules)


def check(text: str, vitals: dict | None = None) -> RedFlagResult:
    a, b = check_text(text), check_vitals(vitals)
    return RedFlagResult(a.matched or b.matched, a.rules + b.rules)

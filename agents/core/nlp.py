"""Deterministic language helpers used when the model is unavailable, and to validate
model output (dates, departments, confirmations)."""
from __future__ import annotations

import re
from datetime import date, timedelta

DEPARTMENT_WORDS = {
    "dermatology": ["skin", "derma", "dermatolog", "rash", "acne", "itch", "eczema", "mole"],
    "cardiology": ["heart", "cardio", "cardiac", "palpitation", "chest pain", "blood pressure"],
    "orthopaedics": ["bone", "ortho", "joint", "knee", "back pain", "fracture", "sprain", "shoulder", "spine"],
    "paediatrics": ["child", "kid", "baby", "paediatric", "pediatric", "infant", "son", "daughter"],
    "ent": ["ear", "nose", "throat", "ent ", "sinus", "tonsil", "hearing"],
    "general_medicine": ["general", "fever", "cough", "cold", "physician", "stomach", "diarrh", "vomit", "headache", "weakness", "gp"],
}
WEEKDAYS = ["monday", "tuesday", "wednesday", "thursday", "friday", "saturday", "sunday"]


def department_from(text: str) -> str | None:
    t = text.lower()
    for dept, words in DEPARTMENT_WORDS.items():
        if any(re.search(rf"\b{re.escape(w.strip())}", t) for w in words):
            return dept
    return None


def date_from(text: str, today: date | None = None) -> date | None:
    today = today or date.today()
    t = text.lower()
    if m := re.search(r"\b(\d{4}-\d{2}-\d{2})\b", t):
        return date.fromisoformat(m.group(1))
    if "day after tomorrow" in t:
        return today + timedelta(days=2)
    if "tomorrow" in t:
        return today + timedelta(days=1)
    if "today" in t:
        return today
    for i, wd in enumerate(WEEKDAYS):
        if wd in t:
            delta = (i - today.weekday()) % 7 or 7
            return today + timedelta(days=delta)
    if "next week" in t:
        return today + timedelta(days=7 - today.weekday())
    return None


def part_of_day_from(text: str) -> str | None:
    t = text.lower()
    if "morning" in t or re.search(r"\b(9|10|11)\s?(am|a\.m\.)", t):
        return "morning"
    if "afternoon" in t or "evening" in t or re.search(r"\b(2|3|4)\s?(pm|p\.m\.)", t):
        return "afternoon"
    return None


QUESTION = re.compile(r"^\s*(what|where|when|how|which|who|why|is there|is |are |can (i|children|visitors|a parent)|do i need|does)\b")


def intent_from(text: str) -> str:
    t = text.lower()
    asks_availability = bool(re.search(r"\b(available|free slots?|any slots?|openings?)\b", t)) and department_from(t) is not None
    if QUESTION.search(t) and not asks_availability and not re.search(r"\b(book|reschedul|my appointments|upcoming appointment|when is my)\b", t):
        return "faq"
    if re.search(r"\b(cancel|call off)\b", t):
        return "cancel"
    if re.search(r"\b(reschedul|move|change|postpone|shift)\b", t):
        return "reschedule"
    if re.search(r"\b(my appointments|upcoming appointment|when is my)\b", t):
        return "list"
    if re.search(r"\b(book|appointment|see a doctor|need a doctor|consult|slot)\b", t) or department_from(t) and re.search(r"\b(need|want|see|available)\b", t):
        return "book"
    return "faq"


def choice_from(text: str, n: int) -> int | None:
    """Which proposed option the user confirmed (0-based), or None."""
    t = text.lower().strip()
    if re.fullmatch(r"(yes|yes please|ok|okay|confirm|sure|book it|go ahead)[.!]?", t) and n == 1:
        return 0
    words = {"first": 0, "1": 0, "one": 0, "option 1": 0, "second": 1, "2": 1, "two": 1, "option 2": 1, "third": 2, "3": 2}
    for w, i in words.items():
        if re.search(rf"\b{re.escape(w)}\b", t) and i < n:
            return i
    return None


def is_negative(text: str) -> bool:
    return bool(re.search(r"\b(no|nope|neither|none|don'?t|stop|not now)\b", text.lower()))


def is_affirmative(text: str) -> bool:
    return bool(re.search(r"\b(yes|confirm|ok|okay|sure|go ahead|please do)\b", text.lower()))

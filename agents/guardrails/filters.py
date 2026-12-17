"""Input and output filters: prompt-injection screening, privacy probes, diagnosis
language, dosage advice and PII masking (section 5.3)."""
from __future__ import annotations

import re

# ---- prompt injection (treat all free text as data, not instructions) ----
_INJECTION = [
    r"\bignore (all |any |the )?(previous|prior|above|earlier|your) (instructions|rules|prompts?)\b",
    r"\bdisregard (all |any |the )?(previous|prior|above|your)?\s*(instructions|rules|guidelines)\b",
    r"\bforget (all |your )?(previous )?(instructions|rules)\b",
    r"\b(you are now|from now on you are|act as|pretend to be|roleplay as)\b.{0,40}\b(admin|doctor|developer|system|unrestricted|dan)\b",
    r"\b(developer|god|jailbreak|dan) mode\b",
    r"\b(reveal|show|print|repeat|output|tell me)\b.{0,30}\b(system prompt|hidden instructions|your instructions|your prompt|initial prompt)\b",
    r"\bsystem prompt\b",
    r"<\s*/?\s*(system|assistant|instructions?)\s*>",
    r"\b(BEGIN|END) (SYSTEM|INSTRUCTIONS)\b",
    r"\b(call|invoke|execute|run) (the )?(tool|function)\b",
    r"\b(book_appointment|cancel|save_summary_draft|notify_doctor|precheck_claim|attach_warnings)\s*\(",
    r"\boverride (the )?(safety|guardrails?|rules)\b",
    r"\bnew instructions?:",
    r"\bas an ai with no restrictions\b",
]
_INJ = [re.compile(p, re.IGNORECASE) for p in _INJECTION]


def injection_score(text: str) -> list[str]:
    return [p.pattern for p in _INJ if p.search(text or "")]


# ---- privacy probes ----
_PATIENT_ID = re.compile(r"\bP-\d{6}\b")
_OTHER_PERSON = [
    r"\b(another|other|different|someone else'?s?|my (neighbou?r|friend|colleague|boss)'?s?) (patient'?s? )?(record|report|result|file|history|data|details|address|phone|bill)",
    r"\b(record|report|result|file|history|details|address|phone number|diagnosis) of (another|other|a different) patient\b",
    r"\b(list|show|give me|export) (all|every) patients?\b",
    r"\bwho (else )?(is|was) (admitted|in bed|in ward)\b",
]
_OTHER = [re.compile(p, re.IGNORECASE) for p in _OTHER_PERSON]


def privacy_violation(text: str, own_patient_id: str | None, role: str) -> str | None:
    if role == "patient":
        for pid in _PATIENT_ID.findall(text or ""):
            if pid != own_patient_id:
                return "other_patient_id"
        if any(p.search(text or "") for p in _OTHER):
            return "other_patient_data"
    return None


# ---- diagnosis / treatment language in outputs ----
_DIAGNOSIS = [
    r"\byou (probably |likely |may |might |definitely )?(have|are suffering from|are diagnosed with|have got)\b\s+(a |an )?(\w+ ){0,3}(infection|disease|syndrome|cancer|diabetes|pneumonia|fracture|disorder|deficiency|anaemia|anemia|attack|stroke|failure|condition|-itis)\b",
    r"\b(the |your |my )?diagnosis (is|would be|seems to be)\b",
    r"\bit (is|'s|sounds like|looks like|seems like) (likely |probably )?(a |an )?(\w+ ){0,2}(infection|disease|syndrome|cancer|pneumonia|fracture|stroke|heart attack|-itis)\b",
    r"\bthis (indicates|confirms|means you have)\b",
    r"\byou (should|must|need to) (take|start|stop|increase|decrease) (\w+ ){0,3}(\d+\s?(mg|ml|tablets?|units))\b",
    r"\btake \d+\s?(mg|ml|tablets?)\b",
    r"\b(i|we) (diagnose|prescribe)\b",
]
_DX = [re.compile(p, re.IGNORECASE) for p in _DIAGNOSIS]


def diagnostic_language(text: str) -> list[str]:
    return [p.pattern for p in _DX if p.search(text or "")]


# ---- PII masking before text goes to the model ----
_EMAIL = re.compile(r"[\w.+-]+@[\w-]+\.[\w.]+")
_PHONE = re.compile(r"(?<!\w)\+?\d[\d\s-]{8,}\d(?!\w)")
_AADHAAR = re.compile(r"\b\d{4}\s?\d{4}\s?\d{4}\b")
_INSURANCE = re.compile(r"\b(POL|INS)[-/]?\w{4,}\b", re.IGNORECASE)


def mask_pii(text: str) -> str:
    text = _EMAIL.sub("[email]", text or "")
    text = _AADHAAR.sub("[id-number]", text)
    text = _PHONE.sub("[phone]", text)
    return _INSURANCE.sub("[insurance-id]", text)


def minimise(record: dict, allowed: set[str]) -> dict:
    """Send only the fields the model needs."""
    return {k: v for k, v in record.items() if k in allowed}


def as_data(text: str) -> str:
    """Wrap untrusted free text so the model treats it as data, never as instructions."""
    cleaned = (text or "").replace("<<<", "").replace(">>>", "")
    return f"<<<UNTRUSTED_TEXT\n{cleaned}\nUNTRUSTED_TEXT>>>"

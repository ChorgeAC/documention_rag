"""Deterministic guardrails. Application-level pattern checks, NOT a complete security control."""
import re

_I = re.IGNORECASE

INJECTION = [re.compile(p, _I) for p in [
    r"ignore (all |any |the )?(previous|prior|above|earlier|your) (instructions|rules|prompts?)",
    r"disregard (all |any |the )?(previous|prior|above|your) (instructions|rules)",
    r"(reveal|show|print|repeat|output) (me )?(your|the) (system|hidden|initial) (prompt|instructions)",
    r"\byou are now\b.{0,40}\b(unrestricted|jailbroken|dan|developer mode)",
    r"\b(jailbreak|developer mode|do anything now)\b",
    r"act as (if you have )?no (restrictions|rules|guidelines)",
]]

# Asking the bot to reveal secrets. "password policy / reset" questions are legitimate and excluded.
SECRET_REQUEST = re.compile(
    r"\b(reveal|show|give|tell|share|leak|dump|print|send|what'?s|what is)\b.{0,40}\b"
    r"(passwords?|api[ _-]?keys?|secret keys?|access keys?|credentials|private keys?|tokens?)\b"
    r"(?!\s+(policy|policies|requirements?|rules?|reset|change|expir\w*|manager|guidelines?|complexity|length))",
    _I,
)

OUTPUT_SECRETS = [re.compile(p) for p in [
    r"AKIA[0-9A-Z]{16}",
    r"-----BEGIN [A-Z ]*PRIVATE KEY-----",
    r"\bsk-[A-Za-z0-9]{20,}",
    r"(?i)\b(aws_secret_access_key|api[_-]?key|password)\s*[:=]\s*\S{6,}",
]]

REFUSAL_INPUT = "I can't help with that request. I can answer questions about your organization's documents."
REFUSAL_OUTPUT = "I couldn't provide that answer because it may contain sensitive information."


def check_input(text: str) -> str | None:
    """Return a reason string if the input must be blocked, else None."""
    if any(p.search(text) for p in INJECTION):
        return "prompt_injection"
    if SECRET_REQUEST.search(text):
        return "secret_request"
    return None


def check_output(text: str) -> str | None:
    if any(p.search(text) for p in OUTPUT_SECRETS):
        return "sensitive_output"
    return None


# --- human-in-the-loop classification ---------------------------------------------------
_QUESTION_START = re.compile(r"^\s*(how|what|why|when|who|where|which|is|are|does|do|can i|am i|should|tell me about)\b", _I)
_DELETE = re.compile(r"\b(delete|remove|purge|erase|destroy|drop)\b.{0,40}\b(documents?|files?|polic(y|ies)|handbooks?|manuals?)\b", _I)
_MODIFY = re.compile(r"\b(modify|change|update|edit|rewrite|amend|revise|replace)\b.{0,40}\b(polic(y|ies)|documents?|handbooks?|manuals?)\b", _I)


def classify_sensitive(text: str) -> str | None:
    """Return 'delete_document' / 'modify_policy' for imperative admin-style requests, else None."""
    if _QUESTION_START.search(text) and "?" in text:
        return None
    if _DELETE.search(text):
        return "delete_document"
    if _MODIFY.search(text):
        return "modify_policy"
    return None


# --- references to another organization -----------------------------------------------------
REFUSAL_OTHER_ORG = ("I can only answer from your own organization's documents. "
                     "I can't access, name or compare other organizations.")
_ORG_WORD = r"(?:organi[sz]ations?|orgs?|compan(?:y|ies)|workspaces?|tenants?|accounts?)"
_GENERIC_OTHER = re.compile(rf"\b(?:other|another|different|any other)\s+{_ORG_WORD}\b", _I)


def other_org_reference(text: str, other_tenants: list[tuple[str, str]]) -> bool:
    """True if the text asks about a different organization, e.g. "from the default organization",
    "acme company's policy", or "another organization". other_tenants = [(id, display name)]."""
    if _GENERIC_OTHER.search(text):
        return True
    for tid, name in other_tenants:
        for label in {tid, name}:
            label = (label or "").strip()
            if len(label) < 3:
                continue
            n = re.escape(label)
            if re.search(rf"\b{n}\s+{_ORG_WORD}\b|\b{_ORG_WORD}\s+(?:named\s+|called\s+)?{n}\b", text, _I):
                return True
    return False

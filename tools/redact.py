"""Masks secrets and shortens automatic journal lines before anything is written.

Journals and transcripts are pushed automatically, so a token that shows up in a question, an
answer or a tool output would otherwise land in Git. Every match is replaced by [redacted].
The patterns stop at quotes and backslashes, so a masked line in a .jsonl transcript stays valid JSON.
"""
import re

MASK = "[redacted]"
LINE_LIMIT = 400  # automatic turn lines: long answers are cut, the full text goes to the session file
_V = r"[^\s\"'\\,;<>]"  # a value character: anything up to a quote, backslash, separator or space

PATTERNS = [
    re.compile(r"-----BEGIN [A-Z ]*PRIVATE KEY-----.*?-----END [A-Z ]*PRIVATE KEY-----", re.S),
    re.compile(r"\bgh[pousr]_[A-Za-z0-9]{36,}"),  # GitHub tokens
    re.compile(r"\bgithub_pat_[A-Za-z0-9_]{50,}"),
    re.compile(r"\bsk-(?:ant-|proj-)?[A-Za-z0-9_-]{20,}"),  # Anthropic and OpenAI keys
    re.compile(r"\bkey_[0-9a-f]{64,}"),  # long hex API keys
    re.compile(r"\bxox[abprs]-[A-Za-z0-9-]{10,}"),  # Slack
    re.compile(r"\bAKIA[0-9A-Z]{16}\b"),  # AWS access key id
    re.compile(r"\bAIza[0-9A-Za-z_-]{35}"),  # Google API key
    re.compile(r"[A-Za-z0-9_~.-]{3}\dQ~[A-Za-z0-9_~.-]{31,34}"),  # Entra ID client secret, also glued to a word
    re.compile(r"\beyJ[A-Za-z0-9_-]{10,}\.[A-Za-z0-9_-]{10,}\.[A-Za-z0-9_-]{10,}"),  # JWT
    re.compile(r"(?i)\bBearer\s+" + _V + r"{20,}"),
    re.compile(r"(?i)\b((?:AccountKey|SharedAccessKey|Password|Pwd)=)" + _V + r"+"),  # connection strings
    re.compile(r"(?i)\b(password|passwd|secret|client_secret|api[_-]?key|access[_-]?token|csrf[_-]?token)"
               r"(\\?[\"']?\s*[:=]\s*\\?[\"']?)"
               r"(?=" + _V + r"*\d)(?=" + _V + r"*[A-Za-z])" + _V + r"{8,}"),  # a word alone is no secret
    # written out in a sentence, also in Dutch: "the VNC password is Kx8pQ2zL", "wachtwoord: ..."
    re.compile(r"(?i)\b((?:[a-z]+-)?(?:wachtwoord|password|passwd|pincode|toegangscode|token)"
               r"(?:\s+(?:van|voor|of|for)\s+\S+)?(?:\s*[:=]\s*|\s+(?:is|was|wordt|=)\s+)[\"'`]?)"
               r"(?=" + _V + r"*\d)(?=" + _V + r"*[A-Za-z])" + _V + r"{6,}"),
]

# Blocks that a coding agent injects into the conversation, they are not what the user said
SYSTEM_BLOCKS = re.compile(
    r"<(system-reminder|task-notification|cross-session-message|local-command-[a-z]+)\b[^>]*>.*?</\1>", re.S)
SYSTEM_TAGS = re.compile(
    r"</?(?:system-reminder|task-notification|cross-session-message|local-command-[a-z]+)\b[^>]*>")


def _mask(match):
    groups = [g for g in match.groups() if g is not None]
    return "".join(groups) + MASK if groups else MASK


def redact(text):
    for pattern in PATTERNS:
        text = pattern.sub(_mask, text)
    return text


def turn_line(text, limit=LINE_LIMIT):
    """One short line for an automatic turn: injected blocks removed, secrets masked first (so a secret is never
    cut in half and left readable), white space collapsed, cut at the limit."""
    line = " ".join(redact(SYSTEM_BLOCKS.sub(" ", text or "")).split())
    return line if len(line) <= limit else line[: limit - 3].rstrip() + "..."


SESSION_MESSAGE_LIMIT = 20000


def session_text(text, limit=SESSION_MESSAGE_LIMIT):
    """The whole message for a session file: injected blocks removed and secrets masked (before any cut),
    line breaks kept."""
    clean = redact(SYSTEM_BLOCKS.sub(" ", text or "")).strip()
    return clean if len(clean) <= limit else clean[: limit - 3].rstrip() + "..."

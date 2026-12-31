"""Secret redaction used by the audit log, publisher and error paths."""
import re

_PATTERNS = [
    re.compile(r"github_pat_[A-Za-z0-9_]{20,}"),
    re.compile(r"gh[pousr]_[A-Za-z0-9]{20,}"),
    re.compile(r"(?i)bearer\s+[A-Za-z0-9._~+/=-]{8,}"),
    re.compile(r"sk-[A-Za-z0-9_-]{20,}"),
    re.compile(r"AIza[0-9A-Za-z_-]{30,}"),
    re.compile(
        r"(?i)(authorization|x-antigravity-csrf-token|x-codeium-csrf-token|set-cookie|cookie)"
        r"\s*[:=]\s*[^\r\n]+"
    ),
    re.compile(
        r"(?i)\b(token|secret|password|passwd|api[_-]?key|csrf[_-]?token|session[_-]?id)\s*[:=]\s*\S+"
    ),
]
_SENSITIVE_KEY = re.compile(
    r"(?i)(token|secret|passw|api_?key|cookie|csrf|authorization|session)"
)
MASK = "[REDACTED]"


def has_token_literal(text):
    """Only concrete credential SHAPES (ghp_, github_pat_, Bearer x, sk-, AIza)."""
    return any(p.search(text) for p in _PATTERNS[:5])


def looks_like_secret(text):
    return any(p.search(text) for p in _PATTERNS)


class Redactor:
    def __init__(self, secrets=None):
        self._secrets = set()
        for s in secrets or []:
            self.register_secret(s)

    def register_secret(self, value):
        """Register a literal secret value to be masked everywhere."""
        if isinstance(value, str) and len(value) >= 6:
            self._secrets.add(value)

    def redact_text(self, text):
        for s in sorted(self._secrets, key=len, reverse=True):
            text = text.replace(s, MASK)
        for p in _PATTERNS:
            text = p.sub(MASK, text)
        return text

    def redact(self, obj):
        if isinstance(obj, str):
            return self.redact_text(obj)
        if isinstance(obj, dict):
            out = {}
            for k, v in obj.items():
                ks = str(k)
                if _SENSITIVE_KEY.search(ks) and not ks.endswith("_env_var"):
                    out[ks] = MASK
                else:
                    out[ks] = self.redact(v)
            return out
        if isinstance(obj, (list, tuple)):
            return [self.redact(v) for v in obj]
        if obj is None or isinstance(obj, (bool, int, float)):
            return obj
        return self.redact_text(str(obj))

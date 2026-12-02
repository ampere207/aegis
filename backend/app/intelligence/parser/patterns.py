"""Language-agnostic detection patterns used by the extractors.

These are deliberately heuristic: the goal is a good-enough architectural map for graph analysis
and LLM reasoning, not a sound data-flow analysis.
"""
import re

# Names that indicate an authentication / authorization check.
AUTH_RE = re.compile(
    r"(auth|login_required|loginrequired|current_user|currentuser|verify_?token|verifytoken|jwt|"
    r"permission|require_?user|requireuser|session_token|is_authenticated|isauthenticated|"
    r"requires_|protect|guard|ensure_?logged|bearer|api_?key_?required|admin_required|"
    r"get_current|decode_session|get_?server_?session|getsession\b|clerk|withauth|currentuser|requirerole|has_?role|check_?permission)",
    re.IGNORECASE,
)

# Names that indicate an auth check is being *skipped* (excluded from AUTH_RE matches).
NO_AUTH_RE = re.compile(r"(no_?auth|skip_?auth|public|allow_?any|permit_?all|anonymous)", re.IGNORECASE)

HTTP_METHODS = {"get", "post", "put", "delete", "patch", "head", "options", "all"}
WRITE_DB_OPS = re.compile(
    r"(insert|update|delete|remove|destroy|create|save|add|merge|commit|upsert|exec|drop|"
    r"bulk|replace|set|put|truncate|alter)",
    re.IGNORECASE,
)

SECRET_NAME_RE = re.compile(
    r"(secret|passw(or)?d|passwd|pwd|api_?key|apikey|access_?key|private_?key|auth_?token|"
    r"access_?token|client_?secret|token|credential)",
    re.IGNORECASE,
)
SECRET_NAME_EXCLUDE_RE = re.compile(r"(_url|_uri|_path|_file|_name|_type|_header|_field|_env|_id$|^is_|_len|_size)", re.IGNORECASE)
PLACEHOLDER_RE = re.compile(
    r"^(change[-_ ]?me.*|changeme|your[-_].*|<.*>|\$\{.*\}|x+|\*+|example.*|dummy.*|test.*|placeholder.*|"
    r"none|null|undefined|todo.*|replace[-_].*|secret|password|dev[-_].*|.*[-_]here)$",
    re.IGNORECASE,
)

# High-confidence credential formats, matched against any string literal.
TOKEN_PATTERNS = [
    ("aws_access_key", re.compile(r"\b(AKIA|ASIA)[0-9A-Z]{16}\b"), "critical"),
    ("github_token", re.compile(r"\b(gh[pousr]_[A-Za-z0-9]{36,}|github_pat_[A-Za-z0-9_]{40,})\b"), "critical"),
    ("slack_token", re.compile(r"\bxox[baprs]-[A-Za-z0-9-]{10,}\b"), "high"),
    ("stripe_live_key", re.compile(r"\b[sr]k_live_[A-Za-z0-9]{16,}\b"), "critical"),
    ("google_api_key", re.compile(r"\bAIza[0-9A-Za-z_\-]{35}\b"), "high"),
    ("private_key", re.compile(r"-----BEGIN (RSA |EC |DSA |OPENSSH |PGP )?PRIVATE KEY"), "critical"),
]

SECURITY_LIBS = {
    "python": re.compile(r"^(cryptography|hashlib|hmac|ssl|secrets|Crypto|Cryptodome|jwt|jose|passlib|bcrypt|argon2|itsdangerous|authlib|oauthlib)(\.|$)"),
    "javascript": re.compile(r"^(crypto|node:crypto|bcrypt|bcryptjs|argon2|jsonwebtoken|jose|helmet|passport.*|express-session|csurf|@nestjs/passport|next-auth|lucia)$"),
    "go": re.compile(r"^(crypto/.*|golang\.org/x/crypto.*|github\.com/golang-jwt/.*|github\.com/dgrijalva/jwt-go.*|github\.com/gorilla/(csrf|sessions))$"),
}


def mask_secret(value: str) -> str:
    if len(value) <= 6:
        return "***"
    return value[:4] + "…" + f"({len(value)} chars)"


def looks_like_secret_value(value: str) -> bool:
    v = value.strip()
    if len(v) < 8 or len(v) > 512 or " " in v:
        return False
    if PLACEHOLDER_RE.match(v):
        return False
    if v.startswith(("http://", "https://", "/", "./", "../")):
        return False
    # Require some entropy: mixed character classes.
    classes = sum(bool(re.search(p, v)) for p in (r"[a-z]", r"[A-Z]", r"[0-9]", r"[^A-Za-z0-9]"))
    return classes >= 2


def is_secret_name(name: str) -> bool:
    return bool(SECRET_NAME_RE.search(name)) and not SECRET_NAME_EXCLUDE_RE.search(name)


def short_name(callee: str) -> str:
    """`self.db.session.execute` -> `execute`; `pkg.Func` -> `Func`."""
    callee = callee.strip()
    callee = re.sub(r"\(.*", "", callee, flags=re.S)
    return re.split(r"[.\s]|->|::|\?\.", callee)[-1] if callee else callee


def compact(text: str, limit: int = 160) -> str:
    text = " ".join(text.split())
    return text if len(text) <= limit else text[: limit - 1] + "…"

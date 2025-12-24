import re
from werkzeug.security import generate_password_hash, check_password_hash

def norm_text(s: str) -> str:
    return (s or "").strip()

def safe_int(s: str, default: int = 0) -> int:
    try:
        return int(s)
    except Exception:
        return default

def email_ok(email: str) -> bool:
    email = (email or "").strip().lower()
    return bool(re.match(r"^[^@\s]+@[^@\s]+\.[^@\s]+$", email))

def hash_pwd(pwd: str) -> str:
    return generate_password_hash(pwd)

def check_pwd(pwd: str, pwd_hash: str) -> bool:
    return check_password_hash(pwd_hash, pwd)

def parse_interests(raw: str) -> str:
    items = []
    for part in (raw or "").split(","):
        p = part.strip()
        if p:
            items.append(p)
    return ", ".join(items[:20])

def map_link(address: str) -> str:
    q = (address or "").strip()
    if not q:
        return ""
    return f"https://www.google.com/maps/search/?api=1&query={q.replace(' ', '+')}"

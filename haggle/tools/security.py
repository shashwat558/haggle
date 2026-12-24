import hashlib
import hmac
import time

SIGNATURE_HEADER = "X-Haggle-Signature"
TIMESTAMP_HEADER = "X-Haggle-Timestamp"
MAX_SKEW_S = 300


def sign(body: bytes, secret: str, timestamp: int) -> str:
    message = str(timestamp).encode() + b"." + body
    return hmac.new(secret.encode(), message, hashlib.sha256).hexdigest()


def signed_headers(body: bytes, secret: str, now: float | None = None) -> dict[str, str]:
    ts = int(now if now is not None else time.time())
    return {
        SIGNATURE_HEADER: sign(body, secret, ts),
        TIMESTAMP_HEADER: str(ts),
        "Content-Type": "application/json",
    }


def verify(
    body: bytes, secret: str, signature: str | None, timestamp: str | None, now: float | None = None
) -> bool:
    if not signature or not timestamp or not timestamp.isdigit():
        return False
    ts = int(timestamp)
    if abs((now if now is not None else time.time()) - ts) > MAX_SKEW_S:
        return False
    return hmac.compare_digest(sign(body, secret, ts), signature)

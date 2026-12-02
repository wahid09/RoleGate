"""RSA signing keys for access tokens (used when ALGORITHM=RS256).

Keys live as PEM files in JWT_KEY_DIR (mount it as a volume). The newest file signs new tokens; every
non-retired file is published at /.well-known/jwks.json so other services can verify tokens with the
public key only. Rotating = add a new key; old tokens stay valid until the old key is pruned.

    python -m app.keys list      show the keys
    python -m app.keys rotate    create a new signing key
    python -m app.keys prune     delete old keys that can no longer have live tokens
"""

import base64
import hashlib
import itertools
import json
import os
import sys
import threading
import time
from dataclasses import dataclass
from pathlib import Path

import jwt
from cryptography.hazmat.primitives import serialization
from cryptography.hazmat.primitives.asymmetric import rsa

from .config import settings

try:  # Linux only; makes first-start key creation safe with several workers
    import fcntl
except ImportError:  # pragma: no cover
    fcntl = None

ALG = "RS256"
GRACE_SECONDS = 3600  # extra time an old key stays published after the last token it signed could expire
_CACHE_TTL = 5.0


@dataclass(frozen=True)
class KeyPair:
    kid: str
    private_key: object
    public_key: object
    created: float
    path: Path

    @property
    def private_pem(self) -> bytes:
        return self.private_key.private_bytes(
            serialization.Encoding.PEM, serialization.PrivateFormat.PKCS8, serialization.NoEncryption()
        )


def _b64(n: int) -> str:
    raw = n.to_bytes((n.bit_length() + 7) // 8, "big")
    return base64.urlsafe_b64encode(raw).rstrip(b"=").decode()


def _numbers(public_key):
    return public_key.public_numbers()


def thumbprint(public_key) -> str:
    """RFC 7638 JWK thumbprint, used as the key id."""
    nums = _numbers(public_key)
    canonical = json.dumps({"e": _b64(nums.e), "kty": "RSA", "n": _b64(nums.n)}, separators=(",", ":"), sort_keys=True)
    return base64.urlsafe_b64encode(hashlib.sha256(canonical.encode()).digest()).rstrip(b"=").decode()


def key_dir() -> Path:
    return Path(settings.JWT_KEY_DIR)


def _load_file(path: Path) -> KeyPair:
    private = serialization.load_pem_private_key(path.read_bytes(), password=None)
    public = private.public_key()
    return KeyPair(thumbprint(public), private, public, path.stat().st_mtime, path)


_lock = threading.Lock()
_cache: tuple[float, tuple, list[KeyPair]] | None = None


def reset_cache() -> None:
    global _cache
    _cache = None


def _scan() -> list[KeyPair]:
    d = key_dir()
    if not d.is_dir():
        return []
    keys = [_load_file(p) for p in d.glob("*.pem")]
    return sorted(keys, key=lambda k: (k.created, k.kid), reverse=True)  # newest first


def _stamp() -> tuple:
    d = key_dir()
    if not d.is_dir():
        return ()
    return tuple(sorted((p.name, p.stat().st_mtime_ns) for p in d.glob("*.pem")))


def _write_new() -> KeyPair:
    d = key_dir()
    d.mkdir(parents=True, exist_ok=True)
    private = rsa.generate_private_key(public_exponent=65537, key_size=settings.JWT_KEY_BITS)
    kid = thumbprint(private.public_key())
    path = d / f"{kid}.pem"
    pem = private.private_bytes(
        serialization.Encoding.PEM, serialization.PrivateFormat.PKCS8, serialization.NoEncryption()
    )
    fd = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
    with os.fdopen(fd, "wb") as fh:
        fh.write(pem)
    reset_cache()
    return _load_file(path)


def rotate() -> KeyPair:
    """Create a new signing key. The previous keys stay published until pruned."""
    with _lock:
        return _write_new()


def _ensure_one() -> None:
    d = key_dir()
    d.mkdir(parents=True, exist_ok=True)
    with open(d / ".lock", "a") as lock_file:
        if fcntl:
            fcntl.flock(lock_file, fcntl.LOCK_EX)
        try:
            if not list(d.glob("*.pem")):
                _write_new()
        finally:
            if fcntl:
                fcntl.flock(lock_file, fcntl.LOCK_UN)


def all_keys() -> list[KeyPair]:
    """Every published key, newest first. Creates the first key on first use."""
    global _cache
    now = time.monotonic()
    if _cache and now - _cache[0] < _CACHE_TTL:
        return _cache[2]
    with _lock:
        stamp = _stamp()
        if not stamp:
            _ensure_one()
            stamp = _stamp()
        if _cache and _cache[1] == stamp:
            _cache = (now, stamp, _cache[2])
        else:
            _cache = (now, stamp, _scan())
        return _cache[2]


def sign(payload: dict) -> str:
    key = all_keys()[0]
    return jwt.encode(payload, key.private_pem, algorithm=ALG, headers={"kid": key.kid})


def verify(token: str, audience: str, issuer: str) -> dict:
    """Verify an RS256 token against our own keys. Raises jwt.PyJWTError on any problem."""
    header = jwt.get_unverified_header(token)
    if header.get("alg") != ALG:
        raise jwt.InvalidAlgorithmError("unexpected algorithm")
    kid = header.get("kid")
    match = next((k for k in all_keys() if k.kid == kid), None)
    if match is None:
        raise jwt.InvalidKeyError("unknown key id")
    return jwt.decode(
        token,
        match.public_key,
        algorithms=[ALG],
        audience=audience,
        issuer=issuer,
        options={"require": ["exp", "iat", "sub", "aud", "iss"]},
    )


def jwks() -> dict:
    keys = []
    for k in all_keys():
        nums = _numbers(k.public_key)
        keys.append({"kty": "RSA", "use": "sig", "alg": ALG, "kid": k.kid, "n": _b64(nums.n), "e": _b64(nums.e)})
    return {"keys": keys}


def prune(now: float | None = None) -> list[str]:
    """Delete old keys whose successor has been signing for longer than a token lives (plus a grace period)."""
    now = now or time.time()
    keys = all_keys()
    horizon = settings.ACCESS_TOKEN_EXPIRE_MINUTES * 60 + GRACE_SECONDS
    removed = []
    for newer, older in itertools.pairwise(keys):
        if now - newer.created > horizon:
            older.path.unlink(missing_ok=True)
            removed.append(older.kid)
    if removed:
        reset_cache()
    return removed


def _main(argv: list[str]) -> int:
    cmd = argv[0] if argv else "list"
    if cmd == "rotate":
        k = rotate()
        print(f"New signing key: {k.kid}")
    elif cmd == "prune":
        gone = prune()
        print("Removed: " + (", ".join(gone) if gone else "nothing"))
    elif cmd == "list":
        for i, k in enumerate(all_keys()):
            print(f"{'signing' if i == 0 else 'verify-only':12} {k.kid}  created {time.ctime(k.created)}")
    else:
        print(__doc__)
        return 2
    return 0


if __name__ == "__main__":
    sys.exit(_main(sys.argv[1:]))

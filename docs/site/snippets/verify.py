# Python 3.11+, `pip install cryptography`. Checks launch data on your own server.
import json
import time
from base64 import urlsafe_b64decode
from urllib.request import urlopen

from cryptography.exceptions import InvalidSignature
from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PublicKey

ISSUER = "https://app.21id.uz"
KEYS_URL = ISSUER + "/.well-known/21id-launch-keys.json"
_cache = {"keys": [], "at": 0.0}


def _b64(text):
    return urlsafe_b64decode(text + "=" * (-len(text) % 4))


def _key_for(kid):
    def find():
        return next((key for key in _cache["keys"] if key["kid"] == kid), None)

    age = time.time() - _cache["at"]
    # Refresh every 5 minutes, or at most every 30 s for an unknown (rotated) key.
    if age > 300 or (not find() and age > 30):
        with urlopen(KEYS_URL, timeout=5) as response:
            _cache.update(keys=json.load(response)["keys"], at=time.time())
    return find()


def verify_launch(data, app_id, keys=None, now=None):
    head, body, signature = data.split(".")
    header = json.loads(_b64(head))
    if header.get("alg") != "EdDSA" or header.get("typ") != "21id-launch+jwt":
        raise ValueError("bad_header")

    kid = header.get("kid")
    jwk = next((k for k in keys if k["kid"] == kid), None) if keys else _key_for(kid)
    if not jwk:
        raise ValueError("unknown_key")
    public = Ed25519PublicKey.from_public_bytes(_b64(jwk["x"]))
    try:
        public.verify(_b64(signature), f"{head}.{body}".encode())
    except InvalidSignature:
        raise ValueError("bad_signature") from None

    claims = json.loads(_b64(body))
    now = time.time() if now is None else now
    if claims["iss"] != ISSUER:
        raise ValueError("wrong_issuer")
    if claims["aud"] != app_id:
        raise ValueError("wrong_audience")
    if not now < claims["exp"] + 30:
        raise ValueError("expired")
    if not claims["iat"] <= now + 30:
        raise ValueError("not_yet_valid")
    return claims

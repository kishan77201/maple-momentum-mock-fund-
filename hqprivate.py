"""Encrypts the HQ's private content for the password screen on docs/hq.html.

  HQ_PASSWORD=... python hqprivate.py owner  private/owner.json   -> docs/hq-owner.json
  HQ_PASSWORD=... python hqprivate.py viewer private/viewer.json  -> docs/hq-viewer.json

AES-256-GCM with a key derived from the password (PBKDF2-SHA256, 600,000 rounds),
decrypted in the browser with WebCrypto. Keep the plaintext OUT of this public repo
(the private/ folder is git-ignored) and never commit a password.
"""
import base64
import json
import os
import sys

from cryptography.hazmat.primitives import hashes
from cryptography.hazmat.primitives.ciphers.aead import AESGCM
from cryptography.hazmat.primitives.kdf.pbkdf2 import PBKDF2HMAC

ITER = 600_000


def encrypt(obj, password: str) -> dict:
    salt, iv = os.urandom(16), os.urandom(12)
    key = PBKDF2HMAC(algorithm=hashes.SHA256(), length=32, salt=salt, iterations=ITER).derive(password.encode())
    ct = AESGCM(key).encrypt(iv, json.dumps(obj, ensure_ascii=False).encode(), None)
    enc = lambda b: base64.b64encode(b).decode()
    return {"v": 1, "iter": ITER, "salt": enc(salt), "iv": enc(iv), "ct": enc(ct)}


def decrypt(box: dict, password: str):
    dec = base64.b64decode
    key = PBKDF2HMAC(algorithm=hashes.SHA256(), length=32, salt=dec(box["salt"]),
                     iterations=box["iter"]).derive(password.encode())
    return json.loads(AESGCM(key).decrypt(dec(box["iv"]), dec(box["ct"]), None))


if __name__ == "__main__":
    role, src = sys.argv[1], sys.argv[2]
    pw = os.environ.get("HQ_PASSWORD")
    if role not in ("owner", "viewer") or not pw:
        sys.exit("usage: HQ_PASSWORD=... python hqprivate.py owner|viewer <plaintext.json>")
    box = encrypt(json.load(open(src)), pw)
    assert decrypt(box, pw) is not None
    os.makedirs("docs", exist_ok=True)
    with open(os.path.join("docs", f"hq-{role}.json"), "w") as fh:
        json.dump(box, fh)
    print(f"wrote docs/hq-{role}.json")

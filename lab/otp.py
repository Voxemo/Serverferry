"""Print the current one-time code for the lab servers (standard library only).

  python lab/otp.py            the code
  python lab/otp.py --secret   the secret, to add to an authenticator app
"""
import base64
import hashlib
import hmac
import os
import pathlib
import struct
import sys
import time

DEFAULT_SECRET = "JBSWY3DPEHPK3PXPJBSWY3DPEHPK3PXP"


def lab_secret() -> str:
    if value := os.environ.get("LAB_TOTP_SECRET"):
        return value
    env_file = pathlib.Path(__file__).with_name(".env")
    if env_file.exists():
        for line in env_file.read_text(encoding="utf-8").splitlines():
            name, _, value = line.partition("=")
            if name.strip() == "LAB_TOTP_SECRET" and value.strip():
                return value.strip().strip("'\"")
    return DEFAULT_SECRET


def totp(secret: str, at: float | None = None) -> str:
    key = base64.b32decode(secret.upper() + "=" * (-len(secret) % 8))
    counter = int(time.time() if at is None else at) // 30
    digest = hmac.new(key, struct.pack(">Q", counter), hashlib.sha1).digest()
    offset = digest[-1] & 15
    return f"{(struct.unpack('>I', digest[offset:offset + 4])[0] & 0x7FFFFFFF) % 1_000_000:06d}"


if __name__ == "__main__":
    print(lab_secret() if "--secret" in sys.argv[1:] else totp(lab_secret()))

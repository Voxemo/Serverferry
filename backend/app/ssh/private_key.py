"""Reads the private key a user logs in with. Like a password it only ever exists in memory."""

import asyncio
import re

import asyncssh

from app.errors import AppError
from app.schemas import ErrorCode

_PUBLIC = re.compile(r"(?:ssh-|ecdsa-|sk-)\S+ AAAA|-----BEGIN (?:RSA )?PUBLIC KEY|---- BEGIN SSH2 PUBLIC KEY")


def _invalid(message: str, hint: str) -> AppError:
    return AppError(ErrorCode.key_invalid, message, hint=hint)


def _load(text: str, passphrase: str) -> asyncssh.SSHKey:
    text = text.lstrip("\ufeff").strip().replace("\r\n", "\n") + "\n"
    if text.startswith("PuTTY-User-Key-File"):
        raise _invalid("This is a PuTTY key (.ppk), which this app cannot read.",
                       "Open it in PuTTYgen, choose Conversions, then Export OpenSSH key, and use the new file.")
    if _PUBLIC.match(text):
        raise _invalid("This is the public half of the key.",
                       "Use the other file, with the same name but without .pub at the end.")
    try:
        key = asyncssh.import_private_key(text, passphrase or None)
    except (asyncssh.KeyImportError, asyncssh.KeyEncryptionError) as exc:
        if passphrase and (isinstance(exc, asyncssh.KeyEncryptionError) or "unable to decrypt" in str(exc).lower()):
            raise AppError(ErrorCode.key_passphrase, "The passphrase does not open this key.",
                           hint="Nothing was sent to the server. Type the passphrase again.") from None
        if not passphrase and "passphrase" in str(exc).lower():
            raise AppError(ErrorCode.key_passphrase, "This key is protected with a passphrase.",
                           hint="Type the passphrase that was chosen when the key was made.") from None
        raise _invalid("This is not a private key this app can read.",
                       "It must be the whole file, from the BEGIN line to the END line.") from None
    except Exception:  # noqa: BLE001 - a damaged key can fail anywhere, and the error may quote it
        raise _invalid("This private key is damaged.", "Copy the whole file again.") from None
    if key.get_algorithm().startswith("sk-"):
        raise _invalid("This key only works together with a USB security key.",
                       "The app runs on another computer and cannot reach it. Use a normal SSH key.")
    return key


async def load(text: str, passphrase: str) -> asyncssh.SSHKey:
    """In a thread, because opening a protected key is slow on purpose."""
    return await asyncio.to_thread(_load, text, passphrase)

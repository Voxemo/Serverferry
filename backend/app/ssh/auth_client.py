"""Answers the server's login questions: the key and the password automatically and once, everything else by the user."""

import re
from collections.abc import Awaitable, Callable

import asyncssh

from app.errors import AppError
from app.schemas import ChallengeField, ErrorCode

BESIDES_KEY = "To log in, this server wants your SSH password too. It is not always the one for sudo."

Ask = Callable[[str | None, list[ChallengeField]], Awaitable[list[str]]]

_WHO = r"(?:unix|linux|ldap|ad|active directory|domain|windows|kerberos|sso|account|login|user|ssh|system|network)"
_PASSWORD = re.compile(
    rf"(?:\(\S+@\S+\) ?)?(?:please )?(?:enter |type )?(?:your |the )?(?:\S+'s )?(?:{_WHO} ){{0,2}}"
    r"(?:password|passwort|kennwort|mot de passe|contraseña|senha|wachtwoord|first factor)"
    r"(?: for \S+)?\s*[:：]?", re.IGNORECASE)
# Any of these near a password prompt means it is not simply asking for the current password.
_NOT_SIMPLE = re.compile(r"expired|new password|change your password|one[- ]?time|\botp\b|verification code", re.IGNORECASE)


def is_password_prompt(prompt: str, echo: bool = False, instructions: str = "") -> bool:
    """Strict on purpose: an unknown prompt goes to the user, a wrong guess costs a failed login."""
    lines = [line.strip() for line in prompt.splitlines() if line.strip()]
    text = re.sub(r"\S+@\S+", "", f"{instructions}\n{prompt}")  # a host may be called otp-server
    if echo or not lines or _NOT_SIMPLE.search(text):
        return False
    return _PASSWORD.fullmatch(lines[-1]) is not None


class AuthClient(asyncssh.SSHClient):
    """asyncssh does not say whether the server rejected an answer or accepted it and wants another
    method. After a partial success the server offers a method it did not offer before, so being asked
    for a method again after answering something means it was rejected. Then we stop: trying further
    would only add failed logins, which fail2ban counts."""

    def __init__(self, password: Callable[[], str | None] | None, ask: Ask, on_lost: Callable[[Exception | None], None],
                 key: asyncssh.SSHKey | None = None):
        self._password = password  # None: there is one, but it is not for this
        self._key = key
        self._with_key = key is not None
        self._ask = ask
        self._on_lost = on_lost
        self._methods_seen: set[str] = set()
        self._answered = False  # since the last method was started
        self.started = False  # the server got as far as asking
        self.sent_credentials = False
        self.last_sent: str | None = None  # the method, so the error can name what was refused
        self.waiting_for_user = False
        self.rejected = False
        self.error: AppError | None = None

    def connection_lost(self, exc: Exception | None) -> None:
        self._on_lost(exc)

    def _may_try(self, method: str) -> bool:
        self.started = True
        if self._answered and method in self._methods_seen:
            self.rejected = True
        repeated_without_answer = not self._answered and method in self._methods_seen
        self._methods_seen.add(method)
        self._answered = False
        return not (self.rejected or self.error or repeated_without_answer)

    def _take_password(self) -> str | None:
        source, self._password = self._password, None
        return source() if source else None

    async def _ask_user(self, instructions: str | None, fields: list[ChallengeField]) -> list[str] | None:
        self.waiting_for_user = True  # stays set if the server hangs up meanwhile, which cancels this
        try:
            answers = await self._ask(instructions, fields)
        except AppError as exc:
            self.error, answers = exc, None
        self.waiting_for_user = False
        return answers

    def _sent(self, method: str) -> None:
        self._answered = self.sent_credentials = True
        self.last_sent = method

    def public_key_auth_requested(self) -> asyncssh.SSHKey | None:
        """Asked again after a refusal. Then nothing else is tried: the password is meant for sudo."""
        if not self._may_try("publickey") or self._key is None:
            return None
        key, self._key = self._key, None
        self._sent("publickey")
        return key

    async def password_auth_requested(self) -> str | None:
        if not self._may_try("password"):
            return None
        password = self._take_password()
        if password is None:
            answers = await self._ask_user(BESIDES_KEY if self._with_key else None,
                                           [ChallengeField(prompt="Password", echo=False)])
            if answers is None:
                return None
            password = answers[0]
        self._sent("password")
        return password

    def password_change_requested(self, prompt: str, lang: str):
        self.error = AppError(ErrorCode.auth_failed, "Your password on this server has expired.",
                              hint="Log in once with a normal SSH client to change it, then connect here again.")
        return NotImplemented

    async def kbdint_auth_requested(self) -> str | None:
        return "" if self._may_try("keyboard-interactive") else None

    async def kbdint_challenge_received(self, name: str, instructions: str, lang: str,
                                        prompts: list[tuple[str, bool]]) -> list[str] | None:
        if self.error:
            return None
        if not prompts:
            return []  # informational round, the server expects an empty answer
        context = "\n".join(filter(None, (name.strip(), instructions.strip())))
        answers: list[str | None] = [None] * len(prompts)
        for i, (prompt, echo) in enumerate(prompts):
            if self._password and is_password_prompt(prompt, echo, context):
                answers[i] = self._take_password()
        open_fields = [i for i, answer in enumerate(answers) if answer is None]
        if open_fields:
            fields = [ChallengeField(prompt=prompts[i][0], echo=prompts[i][1]) for i in open_fields]
            if self._with_key and any(is_password_prompt(field.prompt, field.echo, context) for field in fields):
                context = f"{context}\n{BESIDES_KEY}".strip()
            given = await self._ask_user(context or None, fields)
            if given is None:
                return None
            for i, answer in zip(open_fields, given, strict=True):
                answers[i] = answer
        self._sent("keyboard-interactive")
        return [answer or "" for answer in answers]

"""What git says, in words for people, and without anybody's login."""

import posixpath
import re
from collections.abc import Callable, Iterable
from shlex import quote
from urllib.parse import unquote

from app.errors import AppError
from app.schemas import ErrorCode

# --- logins -------------------------------------------------------------------------

_URL = re.compile(r"""\b([A-Za-z][\w+.-]*://)([^\s'"<>]*)""")
_NO_SCHEME = re.compile(r"""(?<![^\s'"(])[^\s'"/:@]+:[^\s'"/@]+@(?=[\w.-]+[:/])""")  # user:token@host:path
_HEADER = re.compile(r"(authorization\s*:\s*)[^\r\n'\"]+", re.IGNORECASE)


def _without_login(match: re.Match) -> str:
    scheme, rest = match.groups()
    host = re.split(r"[/?#]", rest, maxsplit=1)[0]
    if "@" in host:
        rest = host.rpartition("@")[2] + rest[len(host):]
    elif "@" in rest and not re.fullmatch(r"(\[[\da-fA-F:.]*\]|[^:]*)(:\d*)?", host):
        rest = rest.rpartition("@")[2]  # user:pass/word@host: a slash or ? in the password that should be encoded
    return scheme + re.split(r"[?#]", rest, maxsplit=1)[0]


def clean(text: str) -> str:
    """Cuts logins and queries out of every address. A plain `git@host:path` holds nothing secret and stays."""
    return _HEADER.sub(r"\1***", _NO_SCHEME.sub("", _URL.sub(_without_login, text)))


def _secrets(value: str) -> set[str]:
    """The passwords in an address of the settings, to find them where they are not part of an address."""
    found = set()
    if match := re.match(r"[A-Za-z][\w+.-]*://(.*)", value, re.DOTALL):
        login = match[1].rpartition("@")[0]
        user, _, password = login.partition(":")
        found |= {password, user if len(user) >= 16 else ""}  # a token is often the user name
        found |= set(re.findall(r"[?&][^=&#]*=([^&#]*)", match[1]))
    return {part for item in found for part in (item, unquote(item)) if len(part) >= 5}


def cleaner(addresses: Iterable[str] = (), headers: Iterable[str] = ()) -> Callable[[str], str]:
    words = {word for address in addresses for word in _secrets(address)}
    words |= {word for header in headers for word in header.partition(":")[2].split() if len(word) >= 8}
    known = re.compile("|".join(map(re.escape, sorted(words, key=len, reverse=True)))) if words else None

    def run(text: str) -> str:
        text = clean(text)
        return known.sub("***", text) if known else text
    return run


# --- files that should not go into a repository -------------------------------------

_SAMPLE = re.compile(r"(^|[._-])(example|sample|template|tmpl|tpl|dist|defaults?)([._-]|$)")
_KINDS = [
    (re.compile(r"\.env(\..+|rc)?|.+\.env"), "a .env file usually holds passwords"),
    (re.compile(r"id_(rsa|dsa|ecdsa|ed25519)(_sk)?|.+\.(key|ppk)|privkey\d*\.pem|(.*[._-])?(private|key)\.pem"),
     "it looks like a private key"),
    (re.compile(r".+\.(p12|pfx|jks|keystore|bks|kdbx?)"), "it looks like a key store"),
    (re.compile(r"[._]netrc|\.git-credentials|\.pgpass|\.my\.cnf|\.pypirc|\.htpasswd|\.dockercfg|kubeconfig"
                r"|credentials(\.json)?"), "it usually holds logins"),
]
_LOGIN_PATHS = (".docker/config.json", ".kube/config", ".aws/credentials")
PRIVATE_KEY = "there is a private key in it"


def secret_name(path: str) -> str | None:
    """Why a file with this name probably holds a password or key."""
    name = posixpath.basename(path).lower()
    if _SAMPLE.search(name):
        return None
    if ("/" + path.lower()).endswith(tuple("/" + item for item in _LOGIN_PATHS)):
        return _KINDS[-1][1]
    return next((why for pattern, why in _KINDS if pattern.fullmatch(name)), None)


# --- errors -------------------------------------------------------------------------


def last_words(text: str, limit: int = 600) -> str:
    """The lines that say what is wrong. Everything if git marked none."""
    lines = [line.strip() for line in text.replace("\r", "\n").split("\n") if line.strip()]
    lines = [line for line in lines if not re.match(r"hint:|(From|To) \S+$|Updating [0-9a-f]+\.\.", line)]
    marked = [line for line in lines if re.match(r"error:|fatal:|remote:.*\w", line)]
    return "\n".join(marked or lines)[-limit:]


def files_in_the_way(text: str) -> list[str]:
    """The files that git names when it refuses to overwrite them."""
    found, inside = [], False
    for line in text.split("\n"):
        if re.match(r"error: .*(would be overwritten|would lose untracked|would be removed).*:$", line):
            inside = True
        elif inside and line.startswith("\t"):
            found.append(line[1:])
        else:
            inside = False
            if match := re.match(r"error: (?:Entry|Untracked working tree file) '(.+)' "
                                 r"(?:not uptodate|would be overwritten|would be removed)", line):
                found.append(match[1])
    return list(dict.fromkeys(found))


def in_terminal(owner: str, command: str) -> str:
    return command if owner == "root" else f"sudo -u {quote(owner)} {command}"


def _ssh_command(address: str) -> str | None:
    """How to reach the same server by hand."""
    if match := re.match(r"ssh://(?:([^@/:]+)(?::[^@/]*)?@)?(\[[^\]]+\]|[^/:]+)(?::(\d+))?", address):
        user, host, port = match[1], match[2].strip("[]"), match[3]
    elif "://" not in address and (match := re.match(r"(?:([^@/:]+)@)?([^/:]+):", address)):
        user, host, port = match[1], match[2], None
    else:
        return None
    words = ["ssh", "-T", *(["-p", port] if port else []), f"{user}@{host}" if user else host]
    return " ".join(map(quote, words))


def explain_local(text: str, path: str, owner: str) -> AppError | None:
    """Problems on this server itself, which look the same for every action."""
    def error(message: str, hint: str) -> AppError:
        return AppError(ErrorCode.command_failed, message, hint=hint, detail=last_words(text) or None)
    text = re.sub(r"(?m)^remote: .*$", "", text)  # that is another server
    if re.search(r"No space left on device|Disk quota exceeded", text):
        return error("The disk of this server is full.", "Make space, then try again.")
    if re.search(r"\.lock': File exists|Another git process seems to be running", text):
        return error("Another git command is running in this folder, or one was interrupted.",
                     "Wait a moment and try again. If it stays, a file that ends in .lock was left behind in .git: "
                     "remove it in a terminal when no git is running.")
    if re.search(r"^(error|fatal|warning): (?!.*Permission denied \().*(insufficient permission|Permission denied$)"
                 r"|unable to append to .*Permission denied", text, re.MULTILINE):
        if re.search(r"\.git\b|insufficient permission|cannot lock ref|unable to append", text):
            return error(f"Some files in .git do not belong to {owner}, so git may not change them.",
                         "This happens after someone used git as another user. Run this in a terminal as root: "
                         f"chown -R {quote(owner)}: {quote(posixpath.join(path, '.git'))}")
        return error(f"{owner} may not change some files in this folder.",
                     "They belong to another user. See in the Files tab who owns them.")
    return None


def explain_remote(text: str, code: int, address: str, path: str, owner: str, *, push: bool = False) -> AppError:
    """Why git could not reach the remote repository. `text` and `address` are clean already."""
    if local := explain_local(text, path, owner):
        return local

    def has(pattern: str) -> bool:
        return bool(re.search(pattern, text, re.IGNORECASE | re.MULTILINE))

    def error(message: str, hint: str) -> AppError:
        return AppError(ErrorCode.git_no_access, message, hint=hint, detail=text.strip()[-2000:] or None)
    ssh = _ssh_command(address)
    by_hand = in_terminal(owner, ssh) if ssh else None
    if has(r"ssh: (command )?not found|cannot run ssh|unable to find remote helper"):
        return error("A program that git needs for this address is not installed on this server.",
                     "Install ssh, or git with support for https.")
    if has(r"REMOTE HOST IDENTIFICATION HAS CHANGED"):
        return error("The remote server shows another identity than before.",
                     "Ask whoever runs it whether its key was changed. If not, someone may be in between, so do not go "
                     f"on. If it was, replace the old key in the known_hosts file of {owner}.")
    if has(r"Host key verification failed|No \S+ host key is known"):
        return error(f"{owner} has never connected to the remote server from here, so its identity is unknown.",
                     "Connect once by hand, compare the fingerprint and answer yes. In a terminal as root: "
                     f"{by_hand}" if by_hand else "Connect once by hand in a terminal, as that user.")
    if push and has(r"No space left on device|Disk quota exceeded"):
        return error("The disk of the remote server is full.", "Whoever runs it has to make space there.")
    if push and has(r"marked as read.only|read.only (deploy )?key|Permission to .* denied|not allowed to (push|upload)"
                    r"|write access|unable to create temporary object directory|not permitted to push|deploy key does not"
                    r"|returned error: 403|remote unpack failed|unpacker error|insufficient permission"):
        return error(f"{owner} may read the remote repository, but not write to it.",
                     "Keys on servers are often read-only on purpose. If this server should push, allow writing for its "
                     "key in the settings of the remote repository.")
    if has(r"Permission denied \(|Too many authentication failures|no mutual signature|Load key .*(Permission|invalid)"):
        return error(f"The remote server did not accept the SSH key of {owner}.",
                     f"git runs as {owner} here and uses the keys of that user. Add its public key to the remote "
                     "repository, for example as a deploy key.")
    if has(r"could not read (Username|Password)|terminal prompts disabled|Password for|No such device or address"):
        return error("The remote repository asks for a login, and none is stored on this server.",
                     f"Set up a login for {owner} on the server, for example a deploy key with an address that starts "
                     "with git@. This app does not ask for it and does not keep any.")
    if has(r"Authentication failed|Invalid username or (password|token)|HTTP Basic: Access denied|returned error: 40[13]"
           r"|Access denied"):
        return error("The remote repository refused the login that is stored on this server.",
                     f"It may have expired or been withdrawn. Renew it on the server for {owner}.")
    if has(r"repository.* not found|not found$|does not appear to be a git repository|returned error: 404"
           r"|project you were looking for could not be found|(repository|path) .*does not exist|no such repository"):
        return error("The remote repository was not found.",
                     f"It was moved or deleted, or {owner} has no access: many servers say the same for both.")
    if has(r"couldn't find remote ref"):
        return error("The remote repository does not have this branch any more.",
                     "Switch to another branch.")
    if has(r"certificate (problem|verif|has expired|subject|is not)|SSL routines|gnutls_handshake"):
        return error("The certificate of the remote server is not trusted by this server.",
                     "It may have expired, or its issuer is not known here. Check the clock of this server too.")
    if has(r"HTTP code 407|returned error: 407"):
        return error("A proxy between this server and the remote repository asks for a login.",
                     f"Whoever runs the network can say which proxy settings {owner} needs on this server.")
    if has(r"returned error: (5\d\d|429)"):
        return error("The remote server answered with an error, so git could not go on.",
                     "The connection itself works. The remote server has a problem of its own or is too busy: try again later, "
                     "and tell whoever runs it if it stays.")
    if code in (124, 137, 143) or has(
            r"Could not resolve|Temporary failure in name resolution|Name or service not known|Connection (refused|timed out"
            r"|reset|closed)|Operation timed out|No route to host|Network is unreachable|Failed to connect|Couldn't connect"
            r"|unable to (connect|look up)|kex_exchange|Connection to .* timed out"):
        return error("This server could not reach the remote repository.",
                     "Check the address, and that the network or firewall lets this server connect to it.")
    return error("git could not send the commits." if push else "git could not fetch.", "See what git printed below.")

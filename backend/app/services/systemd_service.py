"""The services that systemd runs on a server: what `systemctl` shows and does.

systemd is asked with `systemctl show`, whose key=value output is the same in old and new versions (`--json` is not).
"""

import re
import shlex
from contextlib import nullcontext
from shlex import quote
from typing import get_args

from app.errors import AppError
from app.events import hub
from app.schemas import (
    UNIT_PATTERN,
    ErrorCode,
    ServicesChangedEvent,
    Unit,
    UnitAction,
    UnitActionResult,
    UnitFile,
    UnitsChangedEvent,
)
from app.services import audit, env_service
from app.ssh.session_manager import InstanceConnection

# Never Environment or ExecStart: they can hold passwords.
PROPERTIES = (
    "Id,Description,LoadState,ActiveState,SubState,UnitFileState,FragmentPath,SourcePath,Type,Result,ExecMainCode,"
    "ExecMainStatus,NRestarts,CanStart,CanStop,CanReload,RefuseManualStart,RefuseManualStop,NeedDaemonReload,"
    "ActiveEnterTimestampMonotonic,InactiveEnterTimestampMonotonic,RequiredBy,BoundBy,RequisiteOf,ConsistsOf,"
    "TriggeredBy")

# Templates (app@.service) are left out: they are no services, and one of them makes `show` stop with an error.
# The names are not always in the first column, because failed ones start with a dot.
LIST = f"""[ -d /run/systemd/system ] || exit 45
SYSTEMD_PAGER= SYSTEMD_COLORS=0; export SYSTEMD_PAGER SYSTEMD_COLORS
{{ systemctl list-unit-files --type=service --no-legend --no-pager
  systemctl list-units --type=service --all --no-legend --no-pager; }} |
  awk '{{ for (i = 1; i <= 2; i++) if ($i ~ /\\.service$/) {{ if ($i !~ /@\\.service$/) print $i; next }} }}' |
  sort -u | tr '\\n' '\\0' | xargs -0 systemctl show -p {PROPERTIES} --
echo; echo "@uptime $(cut -d' ' -f1 /proc/uptime)"
systemctl list-units --type=timer,socket,path --no-legend --no-pager |
  awk '{{ for (i = 1; i <= 2; i++) if ($i ~ /\\.(timer|socket|path)$/) {{ print "@trigger " $i; next }} }}'
for file in /etc/init.d/*; do
  [ -f "$file" ] || continue
  if command -v dpkg >/dev/null; then dpkg -S "$file" >/dev/null 2>&1
  else rpm -qf "$file" >/dev/null 2>&1; fi || echo "@script $file"
done
"""

OWN_FOLDERS = ("/etc/systemd/system/", "/usr/local/lib/systemd/system/")

# Without these nobody can log in, the server is not reachable, or systemd itself breaks.
SYSTEM = re.compile(r"""(
    ssh@.*|sshd@.*|sshd-.*|dropbear|teleport|containerd|cri-docker(d)?
    |NetworkManager.*|network|networking|dhcpcd.*|dhclient.*|wicked.*|netplan.*|connman|ifup@.*|wpa_supplicant.*|iwd
    |firewalld|ufw|nftables|iptables|ip6tables|netfilter-persistent|csf|lfd|shorewall6?
    |openvpn.*|wg-quick@.*|tailscaled|zerotier-one|strongswan.*|ipsec|(snap\.)?amazon-ssm-agent.*
    |sssd.*|nslcd|winbind|dbus.*|polkit.*|systemd-.*|initrd-.*|emergency|rescue
    |(.*-)?getty(@.*|-.*)?|user@.*|user-runtime-dir@.*
)\.service""", re.VERBOSE)
KEEPS_RUNNING = {"ssh": "people log in to this server with it", "docker": "all containers here need it",
                 "system": "the server or its connection depends on it"}

WAIT, DOCKER_WAIT = 45, 150  # for systemctl, which goes on by itself afterwards
WATCH = 3  # a program that cannot run usually ends within this time


def protection(name: str) -> str | None:
    if name in ("ssh.service", "sshd.service"):
        return "ssh"
    if name in ("docker.service", "snap.docker.dockerd.service"):
        return "docker"
    return "system" if SYSTEM.fullmatch(name) else None


# --- reading ------------------------------------------------------------------------


def _blocks(text: str) -> list[dict[str, str]]:
    """What `systemctl show` printed, one dict per unit. xargs may have run it more than once, and then nothing
    separates two units except that the names start again."""
    blocks: list[dict[str, str]] = [{}]
    for line in text.splitlines():
        name, equals, value = line.partition("=")
        if not equals or name in blocks[-1]:
            blocks.append({})
        if equals:
            blocks[-1][name] = value
    return [block for block in blocks if block.get("Id")]


BAD_FILE = "its service file has an error"


def _problem(block: dict[str, str]) -> str:
    if block.get("LoadState") == "bad-setting":
        return BAD_FILE
    result, status = block.get("Result", ""), block.get("ExecMainStatus", "")
    if result == "exit-code" or (result == "start-limit-hit" and block.get("ExecMainCode") == "1"):
        return f"exit code {status}"
    return {"signal": f"killed by signal {status}", "core-dump": "it crashed", "timeout": "it took too long",
            "oom-kill": "out of memory", "watchdog": "it stopped answering",
            "start-limit-hit": "started too often", "resources": "the server could not start it",
            "protocol": "it did not report that it was ready",
            "exec-condition": "its start condition was not met"}.get(result, result.replace("-", " ") or "unknown")


def _state(block: dict[str, str], triggered: bool, age: int | None) -> str:
    active, sub = block.get("ActiveState"), block.get("SubState")
    restarts = int(block.get("NRestarts") or 0)
    if block.get("LoadState") == "bad-setting" and active == "inactive":
        return "failed"  # it cannot start, but systemd calls it inactive
    if sub == "auto-restart" or (active in ("active", "activating") and restarts > 1 and (age is None or age < 60)):
        return "looping"  # between two crashes it looks like any running service
    if active in ("active", "reloading"):
        return "done" if sub == "exited" else "running"
    if active in ("activating", "deactivating", "failed"):
        return {"activating": "starting", "deactivating": "stopping", "failed": "failed"}[active]
    if triggered:
        return "waiting"
    ran = block.get("InactiveEnterTimestampMonotonic", "0") != "0"
    return "finished" if ran and block.get("Type") == "oneshot" else "stopped"


def parse_units(text: str) -> list[Unit]:
    uptime = float(match[1]) if (match := re.search(r"^@uptime ([\d.]+)$", text, re.MULTILINE)) else None
    triggers = set(re.findall(r"^@trigger (\S+)$", text, re.MULTILINE))
    scripts = set(re.findall(r"^@script (.+)$", text, re.MULTILINE))
    # By Id, because an alias such as sshd.service gives the same service again.
    blocks = {block["Id"]: block for block in _blocks(text)
              if block.get("LoadState") not in ("not-found", "error") and re.fullmatch(UNIT_PATTERN, block["Id"])}
    units = {}
    for name, block in blocks.items():
        def yes(key: str, block: dict = block) -> bool:
            return block.get(key) == "yes"
        active = block.get("ActiveState") in ("active", "reloading")
        entered = int(block.get("ActiveEnterTimestampMonotonic" if active else "InactiveEnterTimestampMonotonic") or 0)
        age = max(0, int(uptime - entered / 1e6)) if uptime is not None and entered else None
        triggered_by = [item for item in block.get("TriggeredBy", "").split() if item in triggers]
        state = _state(block, bool(triggered_by), age)
        masked = block.get("LoadState") == "masked"
        path = block.get("FragmentPath", "")
        units[name] = Unit(
            name=name, description=block.get("Description") or name, state=state,
            problem=_problem(block) if state == "failed" or (state == "looping" and block.get("Result") != "success")
            else None,
            restarts=int(block.get("NRestarts") or 0), since_seconds=None if state == "starting" else age,
            boot={"enabled": "on", "enabled-runtime": "on", "disabled": "off"}.get(
                block.get("UnitFileState", ""), "fixed"),
            masked=masked, protected=protection(name),
            own=not masked and (path.startswith(OWN_FOLDERS) and not name.startswith("snap.")
                                or block.get("SourcePath") in scripts),
            can_start=not masked and block.get("CanStart") != "no" and not yes("RefuseManualStart"),
            can_stop=block.get("CanStop") != "no" and not yes("RefuseManualStop"),
            can_reload=yes("CanReload"), triggered_by=triggered_by, needs_daemon_reload=yes("NeedDaemonReload"))
    up = {name for name, unit in units.items() if unit.state in ("running", "done", "starting", "looping")}
    needed_by = {name: {other for key in ("RequiredBy", "BoundBy", "RequisiteOf", "ConsistsOf")
                        for other in block.get(key, "").split()} & units.keys() for name, block in blocks.items()}
    for name, unit in units.items():
        found, todo = set(), [name]
        while todo:
            new = needed_by[todo.pop()] - found - {name}
            found |= new
            todo += new
        unit.also_stops = sorted(found & up)
    return sorted(units.values(), key=lambda unit: unit.name.lower())


async def list_units(conn: InstanceConnection) -> list[Unit]:
    result = await conn.runner.run(LIST, timeout=60)
    if result.exit_code == 45:
        raise AppError(ErrorCode.invalid_request, "This server does not use systemd.",
                       hint="So there are no systemctl services to show.")
    if not (units := parse_units(result.stdout)):
        raise AppError(ErrorCode.command_failed, "systemctl did not list any services.",
                       detail=result.stderr.strip()[-2000:] or None)
    by_name = {unit.name: unit for unit in units}
    for unit in units:
        unit.refused = {action: reason for action in get_args(UnitAction)
                        if (reason := refusal(unit, action, by_name))}
    return units


# --- actions ------------------------------------------------------------------------


def refusal(unit: Unit, action: UnitAction, units: dict[str, Unit]) -> str | None:
    """Why the app does not do this, or None."""
    if unit.protected and not (unit.protected != "system" and action in ("start", "restart")):
        can = "cannot be changed" if unit.protected == "system" else "can only be started and restarted"
        return f"{unit.name} {can} here, because {KEEPS_RUNNING[unit.protected]}."
    if action in ("stop", "restart") and unit.protected != "docker":
        for other in unit.also_stops:
            if (item := units.get(other)) and item.protected:
                return (f"{unit.name} cannot {action} here, because {other} would go down with it, and "
                        f"{KEEPS_RUNNING[item.protected]}.")
    if action in ("start", "restart") and unit.masked:
        return f"{unit.name} is blocked on the server (masked), so it cannot start."
    if action in ("start", "restart") and unit.problem == BAD_FILE:
        return f"{unit.name} cannot start, because {BAD_FILE}."
    if action in ("start", "restart") and not unit.can_start:
        return f"{unit.name} cannot be started by hand, says systemd."
    if action in ("stop", "restart") and not unit.can_stop:
        return f"{unit.name} cannot be stopped by hand, says systemd."
    if action == "reload" and not (unit.can_reload and unit.state == "running"):
        return (f"{unit.name} is not running." if unit.can_reload
                else f"{unit.name} cannot read its settings again while it runs. Restart it instead.")
    if action in ("enable", "disable") and unit.boot == "fixed":
        return f"{unit.name} starts when something else on the server needs it."
    return None


def action_script(action: UnitAction, names: list[str], wait: int) -> str:
    """Prints the state right after systemctl, and for a start once more a few seconds later. The number in
    `@code` is 124 when systemctl was still waiting; systemd then goes on by itself."""
    all_names = " ".join(map(quote, names))
    show = f"systemctl show -p {PROPERTIES} -- {all_names}; echo; echo \"@uptime $(cut -d' ' -f1 /proc/uptime)\""
    # One call, so that systemd finds the right order. For the others one each, because only the exit code tells.
    calls = [all_names] if action in ("start", "stop", "restart") else map(quote, names)
    watch = f"echo @@later; sleep {WATCH}; {show}" if action in ("start", "restart") else ""
    return "SYSTEMD_PAGER= SYSTEMD_COLORS=0; export SYSTEMD_PAGER SYSTEMD_COLORS\n" + "\n".join(
        f"timeout {wait} systemctl --no-ask-password {action} -- {call} >&2; echo \"@code $?\"" for call in calls
    ) + f"\necho; {show}\n{watch}\n"


# Wrong settings would stop ssh and keep it from starting again. The folder only exists while ssh runs.
CHECK_SSH = "mkdir -p -m 0755 /run/sshd; sshd -t"


def judge(action: UnitAction, before: dict, now: dict, unit: Unit, first: dict, code: int, error: str) -> tuple[bool, str]:
    """What became of it, from what systemd says and not from the exit code alone. The dicts are raw blocks."""
    def changed(key: str) -> bool:
        return now.get(key) != before.get(key)
    if action in ("enable", "disable"):
        ok = unit.boot == ("on" if action == "enable" else "off")
        text = "Starts by itself after a reboot" if unit.boot == "on" else "Does not start after a reboot"
        return ok, text if ok else error or "Nothing changed."
    if action == "reload":
        ok = code == 0 and unit.state == "running"
        return ok, "Settings read again" if ok else error or "It did not read its settings."
    if action == "stop":
        if unit.state in ("stopped", "finished", "failed", "waiting"):
            return True, "Stopped" + (f". {unit.triggered_by[0]} can start it again." if unit.triggered_by else "")
        if unit.state == "stopping":
            return True, "Still stopping. The server goes on by itself."
        return False, error or "It is still running."
    crashed = int(now.get("NRestarts") or 0) > int(first.get("NRestarts") or 0)
    if unit.state == "failed" or unit.state == "looping" or crashed:
        return False, f"It started and then ended: {unit.problem or _problem(now)}."
    if unit.state == "starting":
        return True, "Still starting. The server goes on by itself."
    ran = changed("ActiveEnterTimestampMonotonic") or changed("InactiveEnterTimestampMonotonic")
    if unit.state in ("running", "done"):
        if action == "restart" and not ran:
            return False, error or "It was not restarted."
        return True, "Running" if unit.state == "running" else "Done"
    if ran and not code:  # a job, or a program that had nothing to do
        return True, "It ran and finished."
    return False, error or "It did not start."


def _parse_run(text: str, before: list[Unit]) -> tuple[list[int], dict[str, dict], dict[str, dict], dict[str, Unit]]:
    first, _, later = text.partition("@@later\n")
    codes = [int(code) for code in re.findall(r"^@code (\d+)$", first, re.MULTILINE)]
    last = later or first
    # Which timers are active did not change in these seconds, and `own` neither.
    triggers = "\n".join(f"@trigger {item}" for unit in before for item in unit.triggered_by)
    return (codes, {block["Id"]: block for block in _blocks(first)}, {block["Id"]: block for block in _blocks(last)},
            {unit.name: unit for unit in parse_units(f"{last}\n{triggers}\n")})


async def act(conn: InstanceConnection, action: UnitAction, names: list[str]) -> list[UnitActionResult]:
    result = await conn.runner.run(LIST, timeout=60)
    units = {unit.name: unit for unit in parse_units(result.stdout)}
    blocks = {block["Id"]: block for block in _blocks(result.stdout)}
    names = list(dict.fromkeys(names))
    for name in names:
        if name not in units:
            raise AppError(ErrorCode.not_found, f"{name} is not on this server any more.", hint="Reload the list.")
        if reason := refusal(units[name], action, units):
            raise AppError(ErrorCode.invalid_request, reason,
                           hint="You can still do it in the Terminal tab." if units[name].protected else None)
    kinds = {units[name].protected for name in names}
    # A deployment needs Docker the whole time, and none may begin while Docker is away.
    lock = env_service.server_lock(conn, "restarting Docker") if "docker" in kinds else nullcontext()
    async with lock:
        if "ssh" in kinds:
            check = await conn.runner.run(CHECK_SSH, timeout=20)
            if check.exit_code:
                raise AppError(ErrorCode.command_failed, "ssh was left alone, because its settings have an error.",
                               hint="With this error ssh would not start again and nobody could log in.",
                               detail=check.stderr.strip()[-2000:] or None)
        with conn.hold():
            return await _run(conn, action, names, DOCKER_WAIT if "docker" in kinds else WAIT, units, blocks)


async def _run(conn: InstanceConnection, action: UnitAction, names: list[str], wait: int, units: dict[str, Unit],
               before: dict[str, dict]) -> list[UnitActionResult]:
    calls = 1 if action in ("start", "stop", "restart") else len(names)
    try:
        done = await conn.runner.run(action_script(action, names, wait), timeout=wait * calls + WATCH + 20)
    except AppError as exc:
        for name in names:
            await audit.record(conn, f"unit.{action}", name, "unknown", error=exc.info.code)
        raise
    finally:
        hub.to_host(conn.host_key, lambda cid: UnitsChangedEvent(connection_id=cid))
        if any(units[name].protected == "docker" for name in names):
            hub.to_host(conn.host_key, lambda cid: ServicesChangedEvent(connection_id=cid))
    codes, first, now, after = _parse_run(done.stdout, list(units.values()))
    results = []
    for index, name in enumerate(names):
        code = codes[index if calls > 1 else 0] if codes else 1
        unit = after.get(name)
        about = [line for line in done.stderr.splitlines() if name in line] or done.stderr.splitlines()
        error = about[0].strip()[:300] if about else ""
        if unit is None:
            ok, message = False, error or "It is not on this server any more."
        else:
            unit.own, unit.also_stops = units[name].own, units[name].also_stops
            ok, message = judge(action, before[name], now[name], unit, first.get(name, {}), code, error)
        tail = None
        if not ok and action in ("start", "restart"):
            log = await conn.runner.run(f"journalctl -q --no-pager -a -o cat -n 15 -u {quote(name)}", timeout=20)
            tail = log.stdout.strip()[-4000:] or None
        await audit.record(conn, f"unit.{action}", name, "ok" if ok else "failed")
        results.append(UnitActionResult(name=name, ok=ok, message=message, log_tail=tail, unit=unit))
    return results


# --- the service file ---------------------------------------------------------------

DOTS = "••••••"
_WORD = r"[\w.-]*(?:pass(?:word|wd|phrase|code)?|pwd|secret|token|key|credential|dsn)[\w.-]*"
_VALUE = r""""(?:\\.|[^"\\])*"|'[^']*'|[^\s"']+"""
_REFERENCE = re.compile(r"""["']?\$\{?\w+\}?["']?""")  # $TOKEN says nothing about its value
_SECRETS = [
    # A whole quoted word: "--password=two words"
    re.compile(rf"""(?P<keep>(?P<quote>["'])-*{_WORD}[=:])(?P<value>(?:(?!(?P=quote)).)+)""", re.IGNORECASE | re.DOTALL),
    re.compile(rf"(?P<keep>{_WORD}\s*[=:]\s*)(?P<value>{_VALUE})", re.IGNORECASE),
    re.compile(rf"(?P<keep>(?<!\S)-+{_WORD}[\s\\]+)(?P<value>(?!-){_VALUE})", re.IGNORECASE),
    re.compile(r"""(?P<keep>(?:authorization:\s*|\bbearer\s+|\bbasic\s+))(?P<value>[^"'\n]+)""", re.IGNORECASE),
    re.compile(r"""(?P<keep>://[^\s"'/:@]*:)(?P<value>[^\s"']+)(?=@)"""),
    re.compile(r"""(?P<keep>://)(?P<value>[^\s"'/:@]+)(?=@)"""),
]
# Named like a secret, but hold names, paths or a mode.
_HARMLESS = re.compile(r"KeyringMode|PassEnvironment|(Load|Import)Credential(Encrypted)?|PassCredentials|PassSecurity|"
                       r"PassPacketInfo|PassPIDFD|PassFileDescriptorsToExec", re.IGNORECASE)
_DIRECTIVE = re.compile(r"(?P<head>\s*[#;]?\s*(?P<name>[A-Za-z][\w-]*)\s*=)(?P<value>.*)", re.DOTALL)


def _hide_variables(value: str) -> tuple[str, int]:
    """Environment= holds NAME=value words. Only the names stay."""
    try:
        words = shlex.split(re.sub(r"\\\n([#;][^\n]*\n)*", " ", value))
    except ValueError:
        return DOTS, 1
    names = [word.partition("=")[0] for word in words]
    shown = [f"{name}={DOTS}" if re.fullmatch(r"\w+", name) and "=" in word else DOTS
             for name, word in zip(names, words, strict=True)]
    return " ".join(shown), len(shown)


def mask(text: str) -> tuple[str, int]:
    """The file without its secrets, and how many were hidden. When in doubt it hides too much."""
    lines, count = [], 0
    for line in re.findall(r"(?:[^\n]*\\\n(?:[#;][^\n]*\n)*)*[^\n]*\n?", text):  # with the lines it continues on
        body, end = (line[:-1], "\n") if line.endswith("\n") else (line, "")
        match = _DIRECTIVE.fullmatch(body)
        name, head, value = (match["name"], match["head"], match["value"]) if match else ("", "", body)
        if name.lower() == "environment":
            value, found = _hide_variables(value)
            count += found
        elif name.lower().startswith("setcredential"):
            value, count = f"{value.partition(':')[0]}:{DOTS}", count + 1
        elif _HARMLESS.fullmatch(name):
            pass
        elif name and re.fullmatch(_WORD, name, re.IGNORECASE) and value.strip():
            value, count = DOTS, count + 1
        else:
            def hide(match: re.Match) -> str:
                nonlocal count
                if DOTS in match["value"] or _REFERENCE.fullmatch(match["value"]):
                    return match[0]
                count += 1
                return match["keep"] + DOTS
            for secret in _SECRETS:
                value = secret.sub(hide, value)
        lines.append(head + value + end)
    return "".join(lines), count


async def read_file(conn: InstanceConnection, name: str) -> UnitFile:
    result = await conn.runner.run(f"SYSTEMD_PAGER= SYSTEMD_COLORS=0 systemctl cat --no-pager -- {quote(name)}",
                                   timeout=20)
    if result.exit_code and not result.stdout:
        raise AppError(ErrorCode.not_found, f"{name} has no file on this server.", hint="Reload the list.")
    text, hidden = mask(result.stdout)
    return UnitFile(name=name, text=text, hidden=hidden)

"""systemctl services without a server. systemctl_show.txt is real output of the lab (systemd 255)."""

import re
from pathlib import Path

import pytest
from services_fixtures import fake_connection, shell

from app.errors import AppError
from app.schemas import UNIT_PATTERN, UnitActionRequest
from app.services import systemd_service as s
from app.ssh.log_streams import UnitLogQuery

__all__ = ["shell"]

SHOWN = (Path(__file__).parent / "systemctl_show.txt").read_text(encoding="utf-8")


def units(text=SHOWN):
    return {unit.name.removesuffix(".service"): unit for unit in s.parse_units(text)}


def block(name="app", **values):
    values = {"LoadState": "loaded", "ActiveState": "active", "SubState": "running", "Type": "simple", "CanStart": "yes",
              "CanStop": "yes", "UnitFileState": "enabled", "Result": "success", "NRestarts": "0",
              "FragmentPath": f"/etc/systemd/system/{name}.service", "ActiveEnterTimestampMonotonic": "100000000",
              "InactiveEnterTimestampMonotonic": "0"} | values
    return "\n".join([f"Id={name}.service", *(f"{key}={value}" for key, value in values.items())])


def one(**values):
    return units(f"{block(**values)}\n\n@uptime 1000.5\n")["app"]


def test_real_output():
    found = units()
    assert [name for name, unit in found.items() if unit.own] == [
        "acme-api", "acme-broken", "acme-cache", "acme-cleanup", "acme-crashloop", "acme-legacy", "acme-shard@1",
        "acme-shard@2", "acme-stubborn", "acme-web"]
    assert "auditd" not in found  # other units mention it, but it is not installed
    assert found["getty@tty1"].masked
    assert (found["acme-api"].state, found["acme-api"].boot, found["acme-api"].can_reload) == ("running", "on", True)
    assert (found["acme-broken"].state, found["acme-broken"].problem) == ("failed", "exit code 3")
    assert (found["acme-crashloop"].state, found["acme-crashloop"].problem) == ("looping", "exit code 3")
    assert (found["acme-cleanup"].state, found["acme-cleanup"].triggered_by) == ("waiting", ["acme-cleanup.timer"])
    assert found["acme-cleanup"].boot == "fixed"
    assert found["acme-cache"].also_stops == ["acme-web.service"]
    assert found["ssh"].state == "waiting"
    assert found["lab-ready"].state == "done"
    assert {name for name, unit in found.items() if unit.protected} >= {"ssh", "docker", "containerd", "dbus"}


@pytest.mark.parametrize(("values", "state", "problem"), [
    ({}, "running", None),
    ({"SubState": "exited"}, "done", None),
    ({"ActiveState": "reloading", "SubState": "reload"}, "running", None),
    ({"ActiveState": "activating", "SubState": "start-pre"}, "starting", None),
    ({"ActiveState": "deactivating", "SubState": "stop-sigterm"}, "stopping", None),
    # Between two crashes it says "running".
    ({"NRestarts": "7", "ActiveEnterTimestampMonotonic": "999000000", "Result": "exit-code", "ExecMainStatus": "1"},
     "looping", "exit code 1"),
    ({"NRestarts": "7", "ActiveEnterTimestampMonotonic": "999000000"}, "looping", None),
    ({"NRestarts": "7"}, "running", None),  # up for a quarter of an hour since
    ({"ActiveState": "failed", "Result": "oom-kill"}, "failed", "out of memory"),
    ({"ActiveState": "failed", "Result": "signal", "ExecMainStatus": "9"}, "failed", "killed by signal 9"),
    ({"ActiveState": "failed", "Result": "something-new"}, "failed", "something new"),
    ({"ActiveState": "inactive", "SubState": "dead", "InactiveEnterTimestampMonotonic": "5"}, "stopped", None),
    ({"ActiveState": "inactive", "SubState": "dead", "LoadState": "bad-setting"}, "failed",
     "its service file has an error"),
    ({"ActiveState": "inactive", "SubState": "dead", "InactiveEnterTimestampMonotonic": "5", "Type": "oneshot"},
     "finished", None),
])
def test_states(values, state, problem):
    unit = one(**values)
    assert (unit.state, unit.problem) == (state, problem)


def test_age_and_missing_properties():
    assert one().since_seconds == 900
    old = units("Id=app.service\nActiveState=active\nSubState=running\nLoadState=loaded\n")["app"]  # systemd 219
    assert (old.state, old.since_seconds, old.boot, old.can_start) == ("running", None, "fixed", True)


def test_blocks_without_an_empty_line_between_them():
    assert set(units(block("a") + "\n" + block("b"))) == {"a", "b"}


def test_whose_service_it_is():
    assert not one(FragmentPath="/usr/lib/systemd/system/app.service").own
    assert one(FragmentPath="/usr/local/lib/systemd/system/app.service").own
    assert not units(block("snap.lxd.daemon"))["snap.lxd.daemon"].own
    script = block(FragmentPath="/run/systemd/generator.late/app.service", SourcePath="/etc/init.d/app")
    assert not units(script)["app"].own
    assert units(f"{script}\n\n@script /etc/init.d/app\n")["app"].own  # no package owns it


@pytest.mark.parametrize("name", [
    "ssh", "sshd", "docker", "containerd", "NetworkManager", "systemd-networkd", "systemd-logind", "firewalld", "ufw",
    "wg-quick@wg0", "openvpn-client@office", "sssd", "dbus-broker", "getty@tty1", "serial-getty@ttyS0", "user@0",
    "polkit", "networking", "nftables", "tailscaled"])
def test_protected(name):
    assert s.protection(f"{name}.service")


@pytest.mark.parametrize("name", ["nginx", "cron", "postgresql", "my-docker-app", "sshguard", "networker", "acme-dbus",
                                  "docker-cleanup", "userdata", "network-report"])
def test_not_protected(name):
    assert s.protection(f"{name}.service") is None


def test_refusals():
    text = "\n\n".join([
        block("ssh"), block("ssh-helper", RequiredBy="ssh.service"), block("base", BoundBy="ssh-helper.service"),
        block("docker", RequiredBy="ssh.service"), block("dbus"), block("masked", LoadState="masked"),
        block("odd", RefuseManualStart="yes", RefuseManualStop="yes"), block("plain", UnitFileState="static")])
    found = {unit.name: unit for unit in s.parse_units(text)}

    def why(name, action):
        return s.refusal(found[f"{name}.service"], action, found) or ""
    for action in ("stop", "reload", "enable", "disable"):
        assert why("ssh", action)
        assert why("docker", action)
    assert not why("ssh", "restart")
    assert not why("docker", "restart")
    assert all(why("dbus", action) for action in ("start", "stop", "restart", "reload", "enable", "disable"))
    assert "ssh.service would go down with it" in why("base", "stop")  # two steps away
    assert why("base", "restart")
    assert not why("base", "start")
    assert "masked" in why("masked", "start")
    assert why("odd", "start")
    assert why("odd", "stop")
    assert why("plain", "enable")
    assert why("plain", "reload")
    assert not why("plain", "stop")


@pytest.mark.parametrize("name", ["*.service", "-x.service", "a b.service", "a;id.service", "nginx", "a.timer",
                                  "a?.service", "[a].service", "a.service\n", "$(id).service", ".service", "a/b.service"])
def test_names_that_are_refused(name):
    with pytest.raises(ValueError, match="names"):
        UnitActionRequest(action="stop", names=[name])
    with pytest.raises(AppError):
        UnitLogQuery(name).check()


def test_names_with_odd_characters():
    name = r"systemd-fsck@dev-disk-by\x2duuid-1.service"
    assert re.fullmatch(UNIT_PATTERN, name)
    assert UnitActionRequest(action="stop", names=[name]).names == [name]
    assert f"'{name}'" in s.action_script("stop", [name], 5)


def test_log_script():
    script = UnitLogQuery("a.service", search="'; id; '", since="1h30m", follow=False).script()
    assert "--since=-1h30m" in script
    assert "'; id; '" not in script.replace("""''"'"'; id; '"'"''""", "")
    for since in ("yesterday", "1h; id", "2026-12-23", "123"):
        with pytest.raises(AppError):
            UnitLogQuery("a.service", since=since).check()


# --- the service file ---

FILE = r"""# /etc/systemd/system/app.service
[Unit]
Description=Monkey business
[Service]
#Environment=OLD=hide-1
Environment=MODE=hide-2 "DB_PASSWORD=hide-3 hide-4" \
    API=hide-5
  Environment = "URL=http://a:hide-6@b"
Environment="BROKEN=hide-7
SetCredential=db:hide-8
LoadCredential=db:/etc/app/db
EnvironmentFile=-/etc/app/env
PassEnvironment=HOME DB_PASSWORD
KeyringMode=private
ExecStartPre=/bin/sh -c 'export TOKEN="hide-9 hide-10"; run'
ExecStart=/usr/bin/java -Ddb.password=hide-11 -Xmx2g -jar app.jar --port 80 \
    --api-key hide-12 --client-secret \
    hide-13 "--password=hide-14 hide-15" --password ${DB_PASSWORD} --token=$TOKEN
ExecStartPost=/usr/bin/curl -H "Authorization: Bearer hide-16 hide-17" https://u:hide-18@host/x https://hide-19@host/y
ExecReload=/bin/kill -HUP $MAINPID
X-Secret=hide-20 hide-21
# ExecStart=/old --passwd 'hide-22 hide-23'
Environment=A=hide-24 \
# a remark
B=hide-25
[Install]
WantedBy=multi-user.target"""


def test_mask():
    text, hidden = s.mask(FILE)
    assert "hide-" not in text, text
    assert hidden == 19
    for kept in ("Description=Monkey business", f"MODE={s.DOTS} DB_PASSWORD={s.DOTS} API={s.DOTS}",
                 "LoadCredential=db:/etc/app/db", "EnvironmentFile=-/etc/app/env", "PassEnvironment=HOME DB_PASSWORD",
                 "KeyringMode=private", "-Xmx2g -jar app.jar --port 80", "--password ${DB_PASSWORD} --token=$TOKEN",
                 "-HUP $MAINPID", "[Install]\nWantedBy=multi-user.target", "@host/x"):
        assert kept in text, text
    assert s.mask("[Unit]\nDescription=x\n") == ("[Unit]\nDescription=x\n", 0)


# --- the scripts, in real shells ---

STUB = r"""#!/bin/sh
echo "$*" >>/tmp/calls
case "$*" in
  "list-unit-files "*) printf 'b.service enabled\nt@.service static\nc\\x2dd.service static\n' ;;
  "list-units --type=service"*) printf '\342\227\217 a.service loaded failed\n  b.service loaded\n* t@1.service loaded\n' ;;
  "list-units --type=timer"*) printf '  x.timer loaded active\n' ;;
  show*) shift 4; for unit; do printf 'Id=%s\nLoadState=loaded\nActiveState=active\nSubState=running\n\n' "$unit"; done ;;
  *) echo "Job for b.service failed" >&2; exit 1 ;;
esac
"""


async def test_scripts(shell):
    def do(script, data=None):
        done = shell.run_now(script, data)
        assert done.exit_code == 0, done
        return done.stdout
    do("rm -rf /run/systemd /tmp/calls; cat >/usr/local/bin/systemctl; chmod +x /usr/local/bin/systemctl", STUB.encode())
    conn = fake_connection(shell)
    with pytest.raises(AppError, match="does not use systemd"):
        await s.list_units(conn)
    do("mkdir -p /run/systemd/system")
    assert [unit.name for unit in await s.list_units(conn)] == ["a.service", "b.service", r"c\x2dd.service", "t@1.service"]

    done = shell.run_now(s.action_script("restart", ["b.service", r"c\x2dd.service"], 5))
    codes, first, now, after = s._parse_run(done.stdout, [])
    assert codes == [1]
    assert set(first) == set(now) == set(after) == {"b.service", r"c\x2dd.service"}
    assert "Job for b.service failed" in done.stderr
    assert r"--no-ask-password restart -- b.service c\x2dd.service" in do("cat /tmp/calls")
    assert s._parse_run(shell.run_now(s.action_script("enable", ["a.service", "b.service"], 5)).stdout, [])[0] == [1, 1]

"""What the Files tab refuses, and why. Pure functions on real paths (without links)."""

import re
import stat
from dataclasses import dataclass, field
from datetime import UTC, datetime, timedelta
from typing import Literal

from app.errors import AppError
from app.schemas import FILE_NAME_PATTERN, FILE_PATTERN, ErrorCode, FileEntry, Project
from app.services.shell import JOBS

OWN = "/var/lib/serverferry"  # versions, and the trash of the disk it is on
MAIN_TRASH = f"{OWN}/trash"
TRASH = ".serverferry-trash"  # at the top of every other disk

KERNEL = ("/proc", "/sys", "/dev")


def _in(folder: str, names: str) -> list[str]:
    return [f"{folder}/{name}" for name in names.split()]


TOP = set(_in("",
    "bin boot dev etc home lib lib32 lib64 libx32 lost+found media mnt opt proc root run sbin srv sys tmp usr var snap "
    "swapfile swap.img vmlinuz vmlinuz.old initrd.img initrd.img.old"))
# With everything in them.
SYSTEM = [
    "/usr", "/boot", "/bin", "/sbin", "/lib", "/lib32", "/lib64", "/libx32", "/run", "/snap",
    *_in("/etc", 
        "ssh sudoers sudoers.d sudo.conf pam.d pam.conf authselect security passwd passwd- shadow shadow- group group- gshadow gshadow- "
        "subuid subgid login.defs shells securetty nsswitch.conf sssd krb5.conf fstab crypttab mdadm mdadm.conf lvm multipath "
        "hosts hostname resolv.conf machine-id os-release ld.so.conf ld.so.conf.d ld.so.cache ld.so.preload selinux apparmor.d "
        "default/grub grub.d grub.conf grub2.cfg kernel modules modules-load.d modprobe.d dracut.conf dracut.conf.d "
        "initramfs-tools netplan network NetworkManager sysconfig/network sysconfig/network-scripts systemd/network "
        "systemd/system.conf systemd/logind.conf inittab profile environment ufw firewalld nftables.conf iptables"),
    "/var/lib/dpkg", "/var/lib/rpm", "/var/lib/systemd", "/var/lib/docker", "/var/lib/containerd",
]
# Only the folder itself. Everything above one of these is locked too.
FOLDERS = [
    "/usr/local/bin", "/usr/local/sbin", "/usr/local/lib", "/usr/local/etc", "/usr/local/share",
    *_in("/etc", 
        "systemd/system default sysconfig alternatives pki ssl/certs ssl/private cron.d cron.daily cron.hourly cron.weekly "
        "cron.monthly crontab init.d rc.d docker logrotate.d profile.d"),
    *_in("/var", "lib log cache spool/cron tmp run lock mail"),
]
OPEN = re.compile(r"/usr/local/.+|/var/lib/docker/volumes/[^/]+/_data/.+")  # inside SYSTEM, but people's own

NEEDED = "The server needs it to start or to let people in, so it stays where it is."


@dataclass(frozen=True)
class Mount:
    path: str
    kind: str
    read_only: bool


@dataclass(frozen=True)
class Raw:
    """What `stat` says. The path can hold any byte except NUL."""

    path: str
    mode: int
    size: int
    uid: int
    gid: int
    mtime: int
    user: str
    group: str

    @property
    def is_folder(self) -> bool:
        return stat.S_ISDIR(self.mode)

    @property
    def is_file(self) -> bool:
        return stat.S_ISREG(self.mode)

    @property
    def is_link(self) -> bool:
        return stat.S_ISLNK(self.mode)

    @property
    def kind(self) -> Literal["file", "folder", "link", "other"]:
        return "folder" if self.is_folder else "file" if self.is_file else "link" if self.is_link else "other"


@dataclass(frozen=True)
class ProjectPaths:
    project: Project
    folder: str
    env: str
    compose: tuple[str, ...]


@dataclass
class Server:
    """What the rules depend on, as it is now."""

    mounts: list[Mount] = field(default_factory=list)
    homes: set[str] = field(default_factory=set)
    programs: set[str] = field(default_factory=set)
    projects: list[ProjectPaths] = field(default_factory=list)

    def mount_of(self, path: str) -> Mount:
        best = Mount("/", "", False)
        for mount in self.mounts:  # a later one hides an earlier one in the same place
            if inside(path, mount.path) and len(mount.path) >= len(best.path):
                best = mount
        return best

    def trash_of(self, path: str) -> str:
        """The trash on the disk that `path` is on."""
        top = self.mount_of(path).path
        return MAIN_TRASH if self.mount_of(OWN).path == top else f"{top.rstrip('/')}/{TRASH}"

    def project_with(self, path: str) -> ProjectPaths | None:
        """The project that uses this file as its compose file or .env."""
        found = [item for item in self.projects if path == item.env or path in item.compose]
        return max(found, key=lambda item: item.project.status is not None, default=None)

    def projects_in(self, path: str) -> list[ProjectPaths]:
        """Whose compose file or .env this is, or is somewhere in it."""
        return [item for item in self.projects if any(inside(file, path) for file in (item.env, *item.compose))]


def inside(path: str, folder: str) -> bool:
    """Also true for the folder itself."""
    return path == folder or path.startswith(folder.rstrip("/") + "/")


def is_trash(path: str) -> bool:
    return inside(path, MAIN_TRASH) or TRASH in path.split("/")


def read_only(path: str, server: Server) -> str | None:
    """Why nothing can be created or changed in this folder, or in this file."""
    if any(inside(path, folder) for folder in KERNEL):
        return "The system makes these files itself, so they can only be read here."
    if is_trash(path):
        return "This is the trash. Use the list of deleted files to restore something."
    if inside(path, OWN) or inside(path, JOBS):
        return "Serverferry keeps its own files here."
    if server.mount_of(path).read_only:
        return "The server has this disk set to read only."
    return None


def _needed(path: str, server: Server) -> str | None:
    if path == "/" or path in TOP or (any(inside(path, item) for item in SYSTEM) and not OPEN.fullmatch(path)) or any(
            inside(item, path) for item in (*SYSTEM, *FOLDERS, OWN)):
        return NEEDED
    if path in server.homes or re.fullmatch(r"/home/[^/]+", path):
        return "This is the home folder of a user, who could not log in properly without it."
    if re.fullmatch(r".*/\.ssh(/authorized_keys2?)?|.*/\.google_authenticator", path):
        return "People need it to log in, so it stays where it is."
    return None


def locked(path: str, server: Server) -> str | None:
    """Why it cannot be renamed, moved or deleted."""
    if reason := read_only(path, server) or _needed(path, server):
        return reason
    for mount in server.mounts:
        if mount.path == path:
            return "Another disk or file is connected here (a mount point)."
        if inside(mount.path, path):
            return f"Another disk is connected inside it, at {clean(mount.path)}."
    return None


def permissions_refused(path: str, server: Server) -> str | None:
    if reason := read_only(path, server):
        return reason
    return "The server needs these permissions to start or to let people in." if _needed(path, server) else None


def drop_refused(folder: str) -> str | None:
    """Why nothing can be put into this folder without looking at what is in it."""
    if inside(folder, "/etc/sudoers.d"):
        return ("A mistake in this folder would lock everyone out of sudo. Make the file here with New file, so that it "
                "is checked first.")
    return None


def refused(reason: str, hint: str | None = None) -> AppError:
    return AppError(ErrorCode.file_refused, reason, hint=hint)


# --- describing -------------------------------------------------------------------------


def usable(path: str) -> bool:
    """Whether the browser can send it back as it is."""
    if not re.fullmatch(FILE_PATTERN, path) or len(path) > 4096 or not re.fullmatch(FILE_NAME_PATTERN, base(path) or "x"):
        return False
    try:
        path.encode()
    except UnicodeEncodeError:  # bytes that are not UTF-8
        return False
    return len(base(path)) <= 255


def clean(text: str) -> str:
    """Without what JSON or a screen cannot show."""
    text = text.encode("utf-8", "surrogateescape").decode("utf-8", "replace")
    return re.sub(r"[\x00-\x1f\x7f]", "�", text)


def base(path: str) -> str:
    return path.rpartition("/")[2]


def parent(path: str) -> str:
    return path.rpartition("/")[0] or "/"


def when(seconds: int) -> datetime:
    return datetime(1970, 1, 1, tzinfo=UTC) + timedelta(seconds=min(max(seconds, 0), 253402300799))


def make_entry(raw: Raw, server: Server, target_kind: str = "", target: str = "") -> FileEntry:
    path = raw.path
    project = next((item.project.name for item in server.projects if item.folder == path), None) if raw.is_folder else None
    return FileEntry(
        name=clean(base(path)) or "/", path=clean(path), kind=raw.kind, size=raw.size if raw.is_file else None,
        permissions=stat.filemode(raw.mode), mode=f"{stat.S_IMODE(raw.mode):04o}",
        owner=str(raw.uid) if raw.user in ("UNKNOWN", "") else clean(raw.user),
        group=str(raw.gid) if raw.group in ("UNKNOWN", "") else clean(raw.group),
        modified_at=when(raw.mtime), target=clean(target) if raw.is_link else None,
        target_kind=target_kind or None if raw.is_link else None, locked=locked(path, server), project=project,
        usable=usable(path))

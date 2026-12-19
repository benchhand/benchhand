# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""What a traced ``benchhand doctor`` run may do (spec 009, research R13; bead bhn-goo6z): strace's logs of every
process of the run, read against a fixed allowlist, so that anything the list doesn't name fails the run.

The sandbox test traces the run with ``TRACER``: one log per process or thread, every syscall, each descriptor shown
with the object it refers to (``3</real/path>``, ``1<pipe:[7]>``, ``4<TCP:[9]>``), and an exit line at the end of
each log. ``findings`` passes the logs only when there is a log, none is empty, each ends at its exit line, every
line parses, and each call is one of:

(a) a call on the allowlist below that reads files or touches only the process's own memory, signals, pipes and
    children, with every path decoded and resolved against a known base and every descriptor decoded; a write
    goes to a pipe or ``/dev/null`` only, which a child's stdin is opened as;
(b) a create of the audit folder, and a sync of the folder it was made in; or
(c) an ``O_APPEND`` open of the one expected audit file, by its real path, and writes, a lock and a sync on it.

Anything else is a finding named by its code: a line that doesn't parse, a call off the list, a path or descriptor
strace couldn't decode, a relative path without a known base, a write open or a path change, a change through a
descriptor, any socket call, io_uring, an empty or unfinished log, or no log at all.

The honest audit writer opens its file ``O_RDWR|O_APPEND``: it reads the file's last byte with ``pread`` to know
whether a line has to start on a fresh line (benchhand_core/middleware/audit.py, ``_append_line``). A read-write
open is allowed for the audit file, as long as it appends; no open of it may truncate.
"""

from __future__ import annotations

import codecs
import os
import re
from collections.abc import Callable, Iterable
from dataclasses import dataclass
from pathlib import Path

TRACER = ("-ff", "-q", "-y", "-yy", "-s", "65535", "-e", "trace=all", "-e", "signal=none")
"""strace's options: follow every process (``-ff``, one log each), keep the exit lines (``-q``, not ``-qq``), show
each descriptor's path or socket (``-y -yy``), never cut a string (``-s``), every syscall, and no signal lines,
which change nothing."""

UNPARSED, OFF_LIST, UNDECODED, UNRESOLVED = (
    "trace.unparsed",
    "trace.off_list",
    "trace.undecoded",
    "trace.unresolved",
)
WRITE_OPEN, PATH_CHANGE, FD_CHANGE = "trace.write_open", "trace.path_change", "trace.fd_change"
NETWORK, IO_URING = "trace.network", "trace.io_uring"
MISSING, EMPTY, UNFINISHED = "trace.missing", "trace.empty", "trace.unfinished"

# --- the allowlist -------------------------------------------------------------------------------------------

_PROCESS = frozenset(
    {
        # memory
        "brk", "munmap", "mremap", "mprotect", "madvise",
        # threads, signals and identity
        "futex", "set_tid_address", "set_robust_list", "rseq", "gettid", "getpid", "getppid", "getpgid", "getuid",
        "geteuid", "getgid", "getegid", "rt_sigaction", "rt_sigprocmask", "rt_sigreturn", "sigaltstack",
        "restart_syscall", "sched_getaffinity", "getrandom", "uname",
        # children: the probe starts ``uv`` in a session of its own and waits for it
        "clone", "clone3", "vfork", "wait4", "setsid", "exit", "exit_group",
        # pipes and the poll on them
        "pipe2", "dup3", "epoll_create1", "epoll_ctl", "epoll_pwait", "ppoll",
        # x86_64's forms of the calls above, which its glibc still makes
        "arch_prctl", "pipe", "dup2", "poll", "epoll_wait",
    }
)  # fmt: skip
"""Calls that touch only the process itself; ``mmap``, ``kill`` and ``prlimit64`` are checked further below."""
_READ_FD = frozenset(
    {"read", "pread64", "readv", "lseek", "fstat", "fstatfs", "getdents64", "getdents", "close"}
)
"""Calls that read through a descriptor, or close it."""
_READ_AT = frozenset({"newfstatat", "statx", "faccessat", "faccessat2", "readlinkat"})
"""Calls that read a path relative to a descriptor: metadata, access and links."""
_READ_PATH = frozenset({"execve", "getcwd", "stat", "lstat", "access", "readlink"})
"""Calls that name a path and no descriptor: the program a child runs, the working folder, and x86_64's forms of
the calls above."""
_AT = _READ_AT | {"openat", "openat2", "mkdirat"}
"""The calls whose path is relative to the descriptor before it."""
_IOCTLS = frozenset({"TCGETS", "TIOCGWINSZ", "FIOCLEX", "FIONCLEX", "FIONBIO"})
"""The requests ``ioctl`` may make: is this a terminal, how wide is it, close on exec, and don't block (Python's
form of ``F_SETFL`` with ``O_NONBLOCK``)."""
_FCNTLS = frozenset({"F_GETFD", "F_SETFD", "F_GETFL", "F_SETFL", "F_DUPFD", "F_DUPFD_CLOEXEC"})
"""The commands ``fcntl`` may run: descriptor flags and copies, never a lock or a lease."""

_NETWORK = frozenset(
    {
        "socket", "socketpair", "connect", "bind", "listen", "accept", "accept4", "sendto", "sendmsg", "sendmmsg",
        "recvfrom", "recvmsg", "recvmmsg", "setsockopt", "getsockopt", "getsockname", "getpeername", "shutdown",
    }
)  # fmt: skip
_PATH_CHANGES = frozenset(
    {
        "mkdir", "mkdirat", "mknod", "mknodat", "rmdir", "unlink", "unlinkat", "rename", "renameat", "renameat2",
        "link", "linkat", "symlink", "symlinkat", "truncate", "chmod", "fchmodat", "fchmodat2", "chown", "lchown",
        "fchownat", "utime", "utimes", "utimensat", "futimesat", "setxattr", "lsetxattr", "removexattr",
        "lremovexattr", "setxattrat", "removexattrat", "creat", "mount", "umount2", "chroot", "pivot_root",
    }
)  # fmt: skip
_FD_CHANGES = frozenset(
    {
        "fchmod", "fchown", "ftruncate", "fallocate", "fsetxattr", "fremovexattr", "pwrite64", "pwritev",
        "pwritev2", "writev", "copy_file_range", "sendfile", "splice", "tee", "vmsplice", "sync_file_range",
    }
)  # fmt: skip
"""Calls off the list, named by what they are: the finding says which."""

_DEV_NULL = "/dev/null"
"""A child's stdin: ``subprocess`` opens it read-write; it holds nothing."""
_WRITE_FLAGS = ("O_WRONLY", "O_RDWR", "O_CREAT", "O_TRUNC", "O_APPEND", "O_TMPFILE")

# --- what strace prints ----------------------------------------------------------------------------------------

_OBJECT = r"(?:<(?P<{0}>(?:[^<>\\]|\\.)*)(?:<[^<>]*>)?>)?"
"""A descriptor's object after ``-y``: ``</path>``, ``<pipe:[7]>``, or ``</dev/null<char 1:3>>``; ``<`` and ``>``
inside it are escaped."""
_STRING = r'(?:"(?P<path>(?:[^"\\]|\\.)*)"(?P<cut>\.\.\.)?|(?P<raw>[^,]*))'
"""A path argument: a quoted string, cut when ``...`` follows, or what strace prints for one it couldn't read."""
_CALL = re.compile(
    r"^(?P<name>[a-z_][a-z0-9_]*)\((?P<args>.*)\)\s+=\s+(?P<result>-?\d+|0x[0-9a-f]+|\?)"
    + _OBJECT.format("object")
    + r"(?: (?P<errno>E[A-Z0-9_]+))?(?: \(.*\))?$"
)
_UNFINISHED = re.compile(r"^(?P<name>[a-z_][a-z0-9_]*)\((?P<args>.*) <unfinished \.\.\.>$")
_EXIT = re.compile(r"^\+\+\+ (?:exited with \d+|killed by SIG[A-Z0-9]+(?: \(core dumped\))?) \+\+\+$")
_FD_ARGS = re.compile(r"(?P<fd>-?\d+)" + _OBJECT.format("object") + r"(?:, (?P<rest>.*))?$", re.DOTALL)
_AT_ARGS = re.compile(
    r"(?P<dirfd>AT_FDCWD|-?\d+)" + _OBJECT.format("base") + r", " + _STRING + r"(?:, (?P<rest>.*))?$",
    re.DOTALL,
)
_PATH_ARGS = re.compile(_STRING + r"(?:, (?P<rest>.*))?$", re.DOTALL)
_MMAP = re.compile(
    r"\w+, \d+, (?P<prot>[\w|]+), (?P<flags>[\w|]+), (?P<fd>-?\d+)" + _OBJECT.format("object") + r", \w+$"
)
_PIPE = re.compile(r"pipe:\[\d+\]")


@dataclass(frozen=True)
class Allowed:
    """The one folder doctor may create and the audit files it may append to, by their real paths."""

    audit_folder: str
    audit_files: frozenset[str]

    @property
    def syncable(self) -> frozenset[str]:
        """What the audit writer syncs: its file, and the folder above each folder it made."""
        return self.audit_files | {self.audit_folder, os.path.dirname(self.audit_folder)}


@dataclass(frozen=True)
class Call:
    """One traced call: its name, its arguments as strace printed them, and its result."""

    name: str
    args: str
    result: str | None
    errno: str | None = None
    object: str | None = None


@dataclass
class Process:
    """What a log's reader knows of its process: what it may write, the processes of the run, which it may signal,
    and its working folder once a call shows it."""

    allowed: Allowed
    pids: frozenset[int]
    cwd: str | None = None


def _unescape(text: str) -> str:
    """A path as strace printed it, its escapes (``\\n``, ``\\76``, ``\\303``) decoded to the bytes they name."""
    return os.fsdecode(codecs.escape_decode(text.encode("utf-8"))[0])


def real(path: str) -> str:
    """``path`` with its folder's symlinks resolved: where a call on it lands. The run changes no path but the
    audit folder and file, so the folder resolves after the run as it did during it."""
    return os.path.join(os.path.realpath(os.path.dirname(path)), os.path.basename(path))


def _resolve(base: str | None, path: str) -> str | None:
    if os.path.isabs(path):
        return os.path.normpath(path)
    return None if base is None else os.path.normpath(os.path.join(base, path))


# --- the checks ------------------------------------------------------------------------------------------------


def _descriptor(call: Call) -> tuple[re.Match[str] | None, str | None]:
    """The first argument as a descriptor, and why it isn't decoded: a live descriptor needs its object."""
    match = _FD_ARGS.match(call.args)
    if match is None:
        return None, UNDECODED
    live = int(match["fd"]) >= 0 and call.errno != "EBADF"
    return match, UNDECODED if live and match["object"] is None else None


def _object(match: re.Match[str]) -> str | None:
    return None if match["object"] is None else _unescape(match["object"])


def _target(call: Call, process: Process) -> tuple[str | None, re.Match[str] | None, str | None]:
    """The path a call names, resolved against its descriptor or the process's working folder, the match, and why
    the path is unknown."""
    at = call.name in _AT
    match = (_AT_ARGS if at else _PATH_ARGS).match(call.args)
    if match is None or match["path"] is None or match["cut"]:
        return None, match, UNDECODED
    base = process.cwd
    if at:
        base = None if match["base"] is None else _unescape(match["base"])
        if match["dirfd"] == "AT_FDCWD" and base is not None:
            process.cwd = base
    path = _resolve(base, _unescape(match["path"]))
    return path, match, UNRESOLVED if path is None else None


def _read_fd(call: Call, process: Process) -> str | None:
    return _descriptor(call)[1]


def _read_path(call: Call, process: Process) -> str | None:
    if call.name == "getcwd":
        found = _PATH_ARGS.match(call.args)
        process.cwd = _unescape(found["path"]) if found and found["path"] and not found["cut"] else None
        return None if process.cwd else UNDECODED
    return _target(call, process)[2]


def _flags(call: Call, match: re.Match[str]) -> str:
    rest = match["rest"] or ""
    if call.name == "openat2":
        found = re.match(r"\{flags=(?P<flags>[\w|]+)", rest)
        return found["flags"] if found else ""
    return rest.split(", ", 1)[0]


def _open(call: Call, process: Process) -> str | None:
    """A read-only open of a known path, or an append open of the expected audit file by its real path."""
    path, match, unknown = _target(call, process)
    flags = _flags(call, match) if match is not None else ""
    if not flags.startswith("O_"):
        return unknown or UNDECODED
    writes = {flag for flag in flags.split("|") if flag in _WRITE_FLAGS}
    if not writes:
        return unknown
    if unknown or path is None:
        return unknown or UNDECODED
    landed = None if call.object is None else _unescape(call.object)
    if real(path) == _DEV_NULL and landed == _DEV_NULL:
        return None
    audit = process.allowed.audit_files
    appends = "O_APPEND" in writes and not writes & {"O_TRUNC", "O_TMPFILE"}
    return None if appends and real(path) in audit and landed in audit else WRITE_OPEN


def _mkdir(call: Call, process: Process) -> str | None:
    path, _, unknown = _target(call, process)
    if unknown or path is None:
        return unknown or UNDECODED
    return None if real(path) == process.allowed.audit_folder else PATH_CHANGE


def _on(
    objects: Callable[[Allowed], Iterable[str]], pipes: bool = False
) -> Callable[[Call, Process], str | None]:
    """A check that a call on a descriptor is on one of ``objects``, or on a pipe or ``/dev/null`` with ``pipes``."""

    def check(call: Call, process: Process) -> str | None:
        match, unknown = _descriptor(call)
        if match is None or unknown:
            return unknown
        target = _object(match) or ""
        if target in set(objects(process.allowed)) or (
            pipes and (_PIPE.fullmatch(target) or target == _DEV_NULL)
        ):
            return None
        return FD_CHANGE

    return check


def _request(allowed: frozenset[str], keep_audit: bool) -> Callable[[Call, Process], str | None]:
    """A check that an ``ioctl`` or ``fcntl`` asks one of ``allowed``, and with ``keep_audit`` that it leaves the
    audit file's descriptor as it was: its flags hold the append."""

    def check(call: Call, process: Process) -> str | None:
        match, unknown = _descriptor(call)
        if match is None or unknown:
            return unknown
        request = (match["rest"] or "").split(", ", 1)[0]
        if request not in allowed:
            return FD_CHANGE
        on_audit = _object(match) in process.allowed.audit_files
        return FD_CHANGE if keep_audit and on_audit and request == "F_SETFL" else None

    return check


def _mmap(call: Call, process: Process) -> str | None:
    """Memory of the process's own, or a read-only map of a file: a shared writable map would write the file."""
    match = _MMAP.match(call.args)
    if match is None:
        return UNDECODED
    if int(match["fd"]) < 0:
        return None
    if match["object"] is None:
        return UNDECODED
    return FD_CHANGE if "MAP_SHARED" in match["flags"] and "PROT_WRITE" in match["prot"] else None


def _kill(call: Call, process: Process) -> str | None:
    """A signal to a process of the run, or its group: never to a process outside it."""
    target = call.args.split(", ", 1)[0]
    return None if target.lstrip("-").isdigit() and abs(int(target)) in process.pids else OFF_LIST


def _prlimit(call: Call, process: Process) -> str | None:
    """A read of the process's limits: a new limit is off the list."""
    parts = call.args.split(", ")
    return None if len(parts) > 2 and parts[2] == "NULL" else OFF_LIST


def _cd(call: Call, process: Process) -> str | None:
    """A change of folder: the new folder is the base of the process's next relative path, or unknown."""
    if call.name == "fchdir":
        match, unknown = _descriptor(call)
        target = None if match is None or unknown else _object(match)
    else:
        target, _, unknown = _target(call, process)
    if call.result == "0":
        process.cwd = target
    return unknown


_CHECKS: dict[str, Callable[[Call, Process], str | None]] = {
    **dict.fromkeys(_PROCESS, lambda call, process: None),
    **dict.fromkeys(_READ_FD, _read_fd),
    **dict.fromkeys(_READ_AT | _READ_PATH, _read_path),
    **dict.fromkeys(("open", "openat", "openat2"), _open),
    **dict.fromkeys(("mkdir", "mkdirat"), _mkdir),
    **dict.fromkeys(("chdir", "fchdir"), _cd),
    "write": _on(lambda allowed: allowed.audit_files, pipes=True),
    "flock": _on(lambda allowed: allowed.audit_files),
    "fsync": _on(lambda allowed: allowed.syncable),
    "ioctl": _request(_IOCTLS, keep_audit=False),
    "fcntl": _request(_FCNTLS, keep_audit=True),
    "mmap": _mmap,
    "kill": _kill,
    "prlimit64": _prlimit,
}


def _off_list(name: str) -> str:
    if name.startswith("io_uring"):
        return IO_URING
    for names, code in ((_NETWORK, NETWORK), (_PATH_CHANGES, PATH_CHANGE), (_FD_CHANGES, FD_CHANGE)):
        if name in names:
            return code
    return OFF_LIST


def _parse(line: str) -> Call | None:
    done = _CALL.match(line)
    if done is not None:
        return Call(done["name"], done["args"], done["result"], done["errno"], done["object"])
    cut = _UNFINISHED.match(line)
    return None if cut is None else Call(cut["name"], cut["args"], None)


def check_line(line: str, process: Process) -> str | None:
    """The finding code of one log line, or None when the line is allowed."""
    call = _parse(line)
    if call is None:
        return UNPARSED
    check = _CHECKS.get(call.name)
    return _off_list(call.name) if check is None else check(call, process)


def _log_findings(log: Path, allowed: Allowed, pids: frozenset[int]) -> list[str]:
    lines = log.read_text(encoding="utf-8", errors="surrogateescape").splitlines()
    if not lines:
        return [f"{EMPTY}: {log.name} holds no call"]
    process = Process(allowed, pids)
    found = []
    for number, line in enumerate(lines[:-1], 1):
        code = check_line(line, process)
        if code is not None:
            found.append(f"{code}: {log.name}:{number}: {line[:400]}")
    if _EXIT.match(lines[-1]) is None:
        found.append(f"{UNFINISHED}: {log.name} doesn't end at its exit line: {lines[-1][:400]}")
    return found


def findings(trace: Path, allowed: Allowed) -> list[str]:
    """Every finding of the logs ``trace/call.<pid>``, each as ``<code>: <log>:<line>: <call>``."""
    logs = sorted(trace.glob("call.*"))
    if not logs:
        return [f"{MISSING}: strace wrote no log in {trace}"]
    pids = frozenset(int(log.suffix[1:]) for log in logs if log.suffix[1:].isdigit())
    return [finding for log in logs for finding in _log_findings(log, allowed, pids)]

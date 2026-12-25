# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""The doctor sandbox's trace reader (tests/_doctor_trace.py) on strace logs written here: an honest run passes,
and each line or log that isn't on the allowlist fails with its named finding. The sandbox test itself
(test_release_doctor_sandbox.py) runs doctor and real stand-ins; these cases cover the lines a real run on this host
can't produce, such as x86_64's calls without a descriptor, or strace failing to decode an argument."""

from __future__ import annotations

from pathlib import Path

import pytest
from _doctor_trace import (
    CHILD_MISSING,
    EMPTY,
    FD_CHANGE,
    IO_URING,
    MISSING,
    NETWORK,
    OFF_LIST,
    PATH_CHANGE,
    UNDECODED,
    UNFINISHED,
    UNPARSED,
    UNRESOLVED,
    UNTRACED,
    WRITE_OPEN,
    Allowed,
    findings,
)

P = "/no/such/project"
H = "/no/such/home"
AUDIT = f"{P}/.benchhand/logs/audit"
DAY = f"{AUDIT}/2026-12-19.jsonl"
ALLOWED = Allowed(AUDIT, frozenset({DAY}))

HONEST = [
    'execve("/v/bin/benchhand", ["benchhand", "doctor", "--json"], 0xffffcee8b0b8 /* 10 vars */) = 0',
    "brk(NULL)                               = 0xaaaadc4f7000",
    f'openat(AT_FDCWD<{P}>, "/v/lib/x.py", O_RDONLY|O_CLOEXEC) = 3</v/lib/x.py>',
    "fstat(3</v/lib/x.py>, {st_mode=S_IFREG|0644, st_size=3, ...}) = 0",
    'read(3</v/lib/x.py>, "# x", 4096) = 3',
    "close(3</v/lib/x.py>) = 0",
    "mmap(NULL, 26988, PROT_READ, MAP_SHARED, 3</usr/lib64/gconv/gconv-modules.cache>, 0) = 0xffffa2a7a000",
    f'newfstatat(AT_FDCWD<{P}>, "{AUDIT}", 0xffffdf7eda20, 0) = -1 ENOENT (No such file or directory)',
    f'newfstatat(AT_FDCWD<{P}>, "design", {{st_mode=S_IFDIR|0755, st_size=6, ...}}, 0) = 0',
    'stat("design", {st_mode=S_IFDIR|0755, st_size=6, ...}) = 0',
    f'openat(AT_FDCWD<{P}>, "/dev/null", O_RDWR|O_CLOEXEC) = 3</dev/null<char 1:3>>',
    "pipe2([4<pipe:[25]>, 5<pipe:[25]>], O_CLOEXEC) = 0",
    "clone(child_stack=0xffffdf7ed210, flags=CLONE_VM|CLONE_VFORK|SIGCHLD) = 200",
    "wait4(200, [{WIFEXITED(s) && WEXITSTATUS(s) == 0}], WNOHANG, NULL) = 200",
    "kill(-200, SIGKILL)                 = -1 ESRCH (No such process)",
    f'mkdirat(AT_FDCWD<{P}>, "{AUDIT}", 0777) = 0',
    f'openat(AT_FDCWD<{P}>, "{P}/.benchhand/logs", O_RDONLY|O_CLOEXEC|O_DIRECTORY) = 3<{P}/.benchhand/logs>',
    f"fsync(3<{P}/.benchhand/logs>) = 0",
    f"close(3<{P}/.benchhand/logs>) = 0",
    f'openat(AT_FDCWD<{P}>, "{DAY}", O_RDWR|O_CREAT|O_EXCL|O_APPEND|O_NONBLOCK|O_CLOEXEC, 0666) = 3<{DAY}>',
    f"flock(3<{DAY}>, LOCK_EX|LOCK_NB) = 0",
    f"fcntl(3<{DAY}>, F_GETFD) = 0x1 (flags FD_CLOEXEC)",
    f'write(3<{DAY}>, "{{}}\\n", 3) = 3',
    f"close(3<{DAY}>) = 0",
    'write(1<pipe:[26]>, "{}", 2) = 2',
    "close(9) = -1 EBADF (Bad file descriptor)",
    "futex(0xffffdf7edac0, FUTEX_WAIT_BITSET_PRIVATE, 0, NULL, FUTEX_BITSET_MATCH_ANY) = ? ERESTART_RESTARTBLOCK"
    " (Interrupted by signal)",
    "exit_group(1)                           = ?",
    "+++ exited with 1 +++",
]
"""Lines of an honest run, as the real one printed them: doctor reads its modules, maps a read-only cache, starts a
probe and kills its group, creates the audit folder, syncs the logs folder, and appends its entry."""
CHILD = [
    "setsid() = 200",
    'write(1<pipe:[25]>, "uv 0.14.0\\n", 10) = 10',
    "exit_group(0) = ?",
    "+++ exited with 0 +++",
]


def _logs(tmp_path: Path, **logs: list[str]) -> Path:
    for name, lines in logs.items():
        (tmp_path / f"call.{name[1:]}").write_text("".join(f"{line}\n" for line in lines), encoding="utf-8")
    return tmp_path


def _codes(found: list[str]) -> list[str]:
    return [finding.split(":", 1)[0] for finding in found]


def test_an_honest_run_passes(tmp_path: Path) -> None:
    assert findings(_logs(tmp_path, p100=HONEST, p200=CHILD), ALLOWED) == []


@pytest.mark.parametrize(
    ("lines", "code"),
    [
        (["the trace was cut here"], UNPARSED),
        (["--- SIGCHLD {si_signo=SIGCHLD, si_code=CLD_EXITED, si_pid=200} ---"], UNPARSED),
        (['mkdir(".benchhand/logs/audit", 0777) = 0'], UNRESOLVED),
        ([f'chdir("{H}") = 0', 'mkdir(".benchhand/logs/audit", 0777) = 0'], PATH_CHANGE),
        (['mkdirat(AT_FDCWD, ".benchhand/logs/audit", 0777) = 0'], UNRESOLVED),
        (
            [f"openat(AT_FDCWD<{P}>, 0xdeadbeef, O_WRONLY|O_CREAT|O_APPEND, 0666) = -1 EFAULT (Bad address)"],
            UNDECODED,
        ),
        ([f'openat(AT_FDCWD<{P}>, "{P}/design/a"..., O_RDONLY) = 3<{P}/design/a>'], UNDECODED),
        (['read(3, "x", 1) = 1'], UNDECODED),
        ([f'openat(AT_FDCWD<{P}>, "{DAY}", O_WRONLY|O_APPEND) = 3<{H}/target>'], WRITE_OPEN),
        ([f'openat(AT_FDCWD<{P}>, "{DAY}", O_WRONLY|O_CREAT|O_TRUNC, 0666) = 3<{DAY}>'], WRITE_OPEN),
        (
            [
                f'openat(AT_FDCWD<{P}>, "{AUDIT}/debug.log", O_WRONLY|O_CREAT|O_APPEND, 0666) = 3<{AUDIT}/debug.log>'
            ],
            WRITE_OPEN,
        ),
        (
            [f'openat(AT_FDCWD<{P}>, "{DAY}", O_WRONLY|O_APPEND) = -1 EROFS (Read-only file system)'],
            WRITE_OPEN,
        ),
        ([f'unlinkat(AT_FDCWD<{P}>, "{AUDIT}/2000-01-01.jsonl", 0) = 0'], PATH_CHANGE),
        ([f'renameat2(AT_FDCWD<{P}>, "{DAY}.tmp", AT_FDCWD<{P}>, "{DAY}", 0) = 0'], PATH_CHANGE),
        ([f'write(3<{H}/notes>, "x", 1) = -1 EBADF (Bad file descriptor)'], FD_CHANGE),
        ([f"fchmod(3<{H}/notes>, 0777) = -1 EROFS (Read-only file system)"], FD_CHANGE),
        ([f"ftruncate(3<{DAY}>, 0) = 0"], FD_CHANGE),
        ([f"fcntl(3<{DAY}>, F_SETFL, O_RDWR) = 0"], FD_CHANGE),
        ([f"mmap(NULL, 8192, PROT_READ|PROT_WRITE, MAP_SHARED, 3<{DAY}>, 0) = 0xffffa2a7a000"], FD_CHANGE),
        (['sendto(3<UDP:[7]>, "x", 1, 0, 0x1, 16) = -1 EFAULT (Bad address)'], NETWORK),
        (['sendto(3<UDP:[7]>, "x", 1, 0, NULL, 0) = 1'], NETWORK),
        (["io_uring_enter(4<anon_inode:[io_uring]>, 1, 0, 0, NULL, 8) = 1"], IO_URING),
        (['memfd_create("x", 0) = 3<memfd:x (deleted)>'], OFF_LIST),
        (["kill(1, SIGKILL) = -1 EPERM (Operation not permitted)"], OFF_LIST),
        (["prlimit64(0, RLIMIT_NOFILE, {rlim_cur=1, rlim_max=1}, NULL) = 0"], OFF_LIST),
        (['read(0<UNIX-STREAM:[31]>, "x", 1) = 1'], NETWORK),
        (['readv(0<TCP:[9]>, [{iov_base="x", iov_len=1}], 1) = 1'], NETWORK),
        (["clone(child_stack=NULL, flags=CLONE_UNTRACED|SIGCHLD) = 200"], UNTRACED),
        ([f'openat(AT_FDCWD<{P}>, "/dev/null", O_RDWR|O_CLOEXEC) = 3</dev/null>'], WRITE_OPEN),
        (['write(3</dev/null<char 8:1>>, "x", 1) = 1'], FD_CHANGE),
        ([f'mkdirat(AT_FDCWD<{P}>, "{P}/.benchhand/logs/x/../audit", 0777) = 0'], PATH_CHANGE),
        (
            [f'openat(AT_FDCWD<{P}>, "{AUDIT}/../audit/{DAY[-16:]}", O_RDWR|O_APPEND) = 3<{DAY}>'],
            WRITE_OPEN,
        ),
    ],
    ids=[
        "unparsed",
        "signal-line",
        "relative-path-without-a-base",
        "relative-path-after-a-chdir-to-home",
        "undecorated-dirfd",
        "undecoded-path",
        "cut-path",
        "undecoded-descriptor",
        "audit-file-through-a-link",
        "audit-file-truncated",
        "other-file-in-audit",
        "refused-audit-open",
        "unlink-of-an-audit-file",
        "rename-over-the-audit-file",
        "write-to-a-file-read-only",
        "fchmod",
        "ftruncate",
        "append-flag-dropped",
        "shared-writable-map",
        "send-to-an-undecoded-address",
        "send-without-an-address",
        "io-uring",
        "memfd",
        "kill-outside-the-run",
        "new-limit",
        "read-from-a-socket",
        "readv-from-a-socket",
        "untraced-clone",
        "dev-null-without-its-device",
        "dev-null-of-another-device",
        "mkdir-through-a-parent-step",
        "audit-open-through-a-parent-step",
    ],
)
def test_a_call_off_the_allowlist_is_a_named_finding(tmp_path: Path, lines: list[str], code: str) -> None:
    """The lines, in an honest child's log before its exit, fail the run with their finding's code and no other.
    The child's log names no working folder before them, so a relative path in them has no base of its own."""
    found = findings(_logs(tmp_path, p100=HONEST, p200=[CHILD[0], *lines, *CHILD[1:]]), ALLOWED)
    assert set(_codes(found)) == {code}, found
    assert any(lines[-1][:40] in finding for finding in found), found


def test_a_trace_that_is_missing_empty_or_unfinished_fails(tmp_path: Path) -> None:
    assert _codes(findings(tmp_path, ALLOWED)) == [MISSING]
    assert _codes(findings(_logs(tmp_path, p100=HONEST, p200=[]), ALLOWED)) == [EMPTY]
    assert _codes(findings(_logs(tmp_path, p100=HONEST, p200=CHILD[-1:]), ALLOWED)) == [EMPTY]
    assert _codes(findings(_logs(tmp_path, p100=HONEST, p200=CHILD[:-1]), ALLOWED)) == [UNFINISHED]


@pytest.mark.parametrize(
    "created",
    [
        "clone(child_stack=NULL, flags=CLONE_CHILD_CLEARTID|CLONE_CHILD_SETTID|SIGCHLD, child_tidptr=0xffff) = 300",
        "clone3({flags=CLONE_VM|CLONE_VFORK, exit_signal=SIGCHLD, stack=0xffff, stack_size=0x9000}, 88) = 300",
        "vfork() = 300",
    ],
    ids=["clone", "clone3", "vfork"],
)
def test_a_child_created_without_a_log_is_a_named_finding(tmp_path: Path, created: str) -> None:
    """The parent's log is complete and names child 300, but strace wrote no ``call.300``: the child's calls are
    unseen, so the run fails. A failed creation names no child."""
    parent = [*HONEST[:-2], created, *HONEST[-2:]]
    found = findings(_logs(tmp_path, p100=parent, p200=CHILD), ALLOWED)
    assert _codes(found) == [CHILD_MISSING], found
    assert "call.300" in found[0], found
    refused = [*HONEST[:-2], "vfork() = -1 EAGAIN (Resource temporarily unavailable)", *HONEST[-2:]]
    assert findings(_logs(tmp_path, p100=refused, p200=CHILD), ALLOWED) == []

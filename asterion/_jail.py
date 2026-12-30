"""Linux-only child of unshare. Run as PID 1, with an empty environment.

The host sends the trusted driver separately from the JSON payload. Mounts and
limits must succeed before any model-supplied file or command can be executed.
This module is read as source by isolation.py. It has no standalone CLI.
"""

import ctypes as c
import errno
import json
import os
import resource
import signal
import stat
import subprocess
import sys
import tempfile
import time
from pathlib import Path

ROOT = Path("/tmp/root")
LIBC = c.CDLL(None, use_errno=True)
SC = c.CDLL("libseccomp.so.2", use_errno=True)
MS_RDONLY, MS_NOSUID, MS_NODEV, MS_NOEXEC = 1, 2, 4, 8
MS_REMOUNT, MS_BIND = 32, 4096
SAFE = MS_NODEV | MS_NOSUID


def mount(source, target, fs, flags, options=None):
    if LIBC.mount(os.fsencode(source), os.fsencode(target), fs, c.c_ulong(flags), options):
        raise OSError(c.get_errno(), "mount")


def bind(src, dst):
    src = Path(src).resolve(strict=True)
    path = ROOT / dst
    if src.is_dir():
        path.mkdir(parents=True, exist_ok=True)
    else:
        path.parent.mkdir(parents=True, exist_ok=True)
        path.touch()
    mount(src, path, None, MS_BIND)
    mount(src, path, None, MS_REMOUNT | MS_BIND | MS_RDONLY | SAFE)


def prepare(req):
    if os.getpid() != 1 or os.geteuid() != 0:
        raise RuntimeError("namespaces")
    # Refuse an initial-namespace root mapping (including root in a default WSL distro).
    mapping = Path("/proc/self/uid_map").read_text().split()
    if len(mapping) != 3 or int(mapping[1]) == 0 or int(mapping[2]) != 1:
        raise RuntimeError("uid mapping")
    os.chdir("/")
    os.umask(0o022)
    mount("tmpfs", "/tmp", b"tmpfs", SAFE | MS_NOEXEC, b"size=48m,nr_inodes=1024,mode=0700")
    for d in ("usr/bin", "dev", "work", "input", "tmp", "runtime"):
        (ROOT / d).mkdir(parents=True)
    for item in (
        sys.implementation._multiarch,
        f"python{sys.version_info.major}.{sys.version_info.minor}",
    ):
        bind("/usr/lib/" + item, "usr/lib/" + item)
    (ROOT / "usr/lib").chmod(0o555)
    (ROOT / "lib").symlink_to("usr/lib")
    (ROOT / "bin").symlink_to("usr/bin")
    if Path("/lib64").exists():
        bind("/lib64", "lib64")
    # Only named system binaries, never a user's home, /mnt, /proc, or Windows tools.
    for name in (
        "python3",
        "sh",
        "cat",
        "cut",
        "date",
        "echo",
        "env",
        "grep",
        "head",
        "ls",
        "mkdir",
        "mv",
        "cp",
        "printf",
        "pwd",
        "sed",
        "sort",
        "tail",
        "touch",
        "tr",
        "uniq",
        "wc",
        "awk",
        "diff",
        "find",
        "basename",
        "dirname",
        "true",
        "false",
        "sleep",
        "seq",
        "sha256sum",
    ):
        if not req["command"] and name != "python3":
            continue
        src = Path("/usr/bin", name)
        if name in ("python3", "sh") or src.exists():
            bind(src, "usr/bin/" + name)
    (ROOT / "usr/bin/python").symlink_to("python3")
    (ROOT / "dev/null").touch()
    for folder, mapping in (
        ("input", req["inputs"]),
        ("work", req["files"]),
        ("runtime", req["runtime"]),
    ):
        for key, text in mapping.items():
            if not key or key.startswith(".") or Path(key).name != key or "\\" in key:
                raise ValueError("name")
            file = ROOT / folder / key
            file.write_text(text, encoding="utf8")
            if folder != "work":
                file.chmod(0o444)
        if folder != "work":
            (ROOT / folder).chmod(0o555)
    for folder in ("usr/bin", "usr", "dev", ""):
        (ROOT / folder).chmod(0o555)


class Arg(c.Structure):
    _fields_ = [("arg", c.c_uint), ("op", c.c_int), ("mask", c.c_uint64), ("value", c.c_uint64)]


def check(n):
    if n != 0:
        raise RuntimeError("filter")


def restrict(seconds, shell):
    os.chroot(ROOT)
    os.chdir("/work")
    for key, limit in [
        (resource.RLIMIT_CORE, 0),
        (resource.RLIMIT_CPU, seconds),
        (resource.RLIMIT_AS, 192 * 1024**2),
        (resource.RLIMIT_FSIZE, 1024**2),
        (resource.RLIMIT_NOFILE, 48),
        (resource.RLIMIT_NPROC, 12),
    ]:
        resource.setrlimit(key, (limit, limit))
    check(LIBC.prctl(38, 1, 0, 0, 0))  # PR_SET_NO_NEW_PRIVS
    # Drop all effective, permitted and inheritable capabilities, including on exec.
    check(LIBC.prctl(28, 3, 0, 0, 0))  # SECBIT_NOROOT | SECBIT_NOROOT_LOCKED
    header = (c.c_uint32 * 2)(0x20080522, 0)
    check(LIBC.capset(header, (c.c_uint32 * 6)()))
    SC.seccomp_init.restype = c.c_void_p
    ctx = c.c_void_p(SC.seccomp_init(0x00050000 | errno.EPERM))
    if not ctx.value:
        raise RuntimeError("filter")
    allow = 0x7FFF0000
    # Missing syscalls are denied. In particular there is no networking, ptrace,
    # mount, namespace creation, device access, io_uring, or procfs.
    names = """
      read write readv writev pread64 pwrite64 lseek open openat close close_range
      access faccessat faccessat2 stat lstat fstat newfstatat statx statfs fstatfs
      getdents getdents64 getcwd chdir fchdir readlink readlinkat mkdir mkdirat
      rmdir unlink unlinkat rename renameat renameat2 truncate ftruncate utimensat
      fsync fdatasync fcntl flock ioctl dup dup2 dup3 pipe pipe2 sendfile copy_file_range
      fadvise64 umask mmap munmap mremap mprotect madvise brk arch_prctl set_tid_address
      set_robust_list rseq futex getrandom getpid getppid gettid getuid geteuid getgid
      getegid getgroups getpgrp getpgid getsid uname sysinfo getrlimit prlimit64 getrusage
      sched_getaffinity sched_yield time times gettimeofday clock_gettime clock_getres
      nanosleep clock_nanosleep rt_sigaction rt_sigprocmask rt_sigreturn sigaltstack
      rt_sigsuspend rt_sigpending alarm setitimer getitimer poll ppoll select pselect6
      epoll_create1 epoll_ctl epoll_wait epoll_pwait eventfd2 execve wait4
      waitid restart_syscall exit exit_group
    """
    if shell:
        names += " fork vfork"
    for name in names.split():
        num = SC.seccomp_syscall_resolve_name(name.encode())
        if num >= 0:
            check(SC.seccomp_rule_add(ctx, allow, num, 0))
    clone = SC.seccomp_syscall_resolve_name(b"clone")
    # Let shells fork ordinary subprocesses without CLONE_NEW* flags.
    flags = Arg(0, 7, 0x7E020080, 0)  # SCMP_CMP_MASKED_EQ
    if shell:
        check(SC.seccomp_rule_add_array(ctx, allow, clone, 1, c.byref(flags)))
    clone3 = SC.seccomp_syscall_resolve_name(b"clone3")
    if clone3 >= 0:
        check(SC.seccomp_rule_add(ctx, 0x00050000 | errno.ENOSYS, clone3, 0))
    check(SC.seccomp_load(ctx))


def execute(req):
    prepare(req)
    seconds = req["seconds"]
    start = time.monotonic()
    cmd = (
        ["/usr/bin/sh", "-c", req["command"]]
        if req["command"]
        else ["/usr/bin/python3", "-S", "-B", req["script"]]
    )
    env = {
        "PATH": "/usr/bin",
        "HOME": "/work",
        "LANG": "C.UTF-8",
        "LC_ALL": "C.UTF-8",
        "PYTHONPATH": "/runtime",
        "PYTHONUTF8": "1",
        "PYTHONDONTWRITEBYTECODE": "1",
    }
    with tempfile.TemporaryFile(dir="/tmp") as out, tempfile.TemporaryFile(dir="/tmp") as err:
        child = subprocess.Popen(
            cmd,
            env=env,
            stdin=subprocess.DEVNULL,
            stdout=out,
            stderr=err,
            close_fds=True,
            start_new_session=True,
            # The driver is a dedicated single-threaded namespace init.
            preexec_fn=lambda: restrict(seconds, bool(req["command"])),  # noqa: PLW1509
        )
        timed = False
        try:
            child.wait(timeout=seconds)
        except subprocess.TimeoutExpired:
            timed = True
        finally:
            # In this PID namespace the only other processes belong to this job.
            try:
                os.killpg(child.pid, signal.SIGKILL)
            except ProcessLookupError:
                pass
            child.wait()
        out.seek(0)
        err.seek(0)
        stdout = out.read(480001)
        if len(stdout) > 480000:
            raise ValueError("output")
        result = {
            "code": 124 if timed else child.returncode,
            "out": stdout.decode("utf-8", "replace"),
            "err": err.read(12000).decode("utf-8", "replace"),
            "ms": round((time.monotonic() - start) * 1000),
            "files": {},
        }
        if timed:
            result["err"] = "执行超过时间上限"
        if result["code"] == 0:
            total = 0
            for file in (ROOT / "work").iterdir():
                meta = file.lstat()
                if not stat.S_ISREG(meta.st_mode) or meta.st_nlink != 1:
                    raise ValueError("file")
                total += meta.st_size
                if total > 1_500_000 or len(result["files"]) >= 40:
                    raise ValueError("files")
                result["files"][file.name] = file.read_text(encoding="utf-8")
        return result


def main(request):
    try:
        reply = execute(request)
    except (UnicodeError, ValueError):
        reply = {"invalid": True}
    except Exception as exc:  # noqa: BLE001 - never return host paths or privileged diagnostics
        reply = {"unavailable": type(exc).__name__}
    print(json.dumps(reply, ensure_ascii=True, allow_nan=False), flush=True)

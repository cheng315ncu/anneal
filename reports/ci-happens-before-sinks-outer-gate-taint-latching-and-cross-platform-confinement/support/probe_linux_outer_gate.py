#!/usr/bin/env python3
"""Empirical Linux outer-gate process-isolation and taint-latching probe suite.

Tests OS-level isolation primitives relevant to a split-privilege outer-gate
parent process P supervising an untrusted same-UID child process C on Linux:

1. Kernel, sysctl, bubblewrap, and Landlock ABI discovery.
2. PR_SET_DUMPABLE(0) effect on /proc/<pid>/mem ownership and same-UID inspection
   (open, ptrace(PTRACE_ATTACH), process_vm_readv).
3. Same-UID kill(ppid, SIGUSR1) delivery: unconfined vs bwrap --unshare-all
   (PID namespace) vs Landlock ABI v6 LANDLOCK_SCOPE_SIGNAL (Linux 6.12+).
4. Inherited non-O_CLOEXEC file descriptor leakage across bwrap vs O_CLOEXEC
   and close_range(3, ~0, CLOSE_RANGE_CLOEXEC).
5. Abstract Unix domain socket reachability across bwrap without vs with
   --unshare-net (included in --unshare-all) and Landlock ABI v6
   LANDLOCK_SCOPE_ABSTRACT_UNIX_SOCKET.
6. Controlling terminal detachment (--new-session), TIOCSTI behavior, and
   --die-with-parent (PR_SET_PDEATHSIG) teardown on SIGKILL of intermediate parent.
7. Shared bind-mount symlink escape vs openat2(RESOLVE_BENEATH | RESOLVE_NO_SYMLINKS).
8. Unprivileged oom_score_adj bounds and child reversibility back to initial score.

All probes are non-destructive and operate inside an ephemeral TemporaryDirectory.
"""

from __future__ import annotations

import ctypes
import errno
import fcntl
import json
import os
import platform
import pty
import shutil
import signal
import socket
import subprocess
import sys
import tempfile
import termios
import time
from pathlib import Path
from typing import Any

# Linux syscall numbers (x86_64 and aarch64 share 436, 437, 444, 446)
SYS_CLOSE_RANGE = 436
SYS_OPENAT2 = 437
SYS_LANDLOCK_CREATE_RULESET = 444
SYS_LANDLOCK_RESTRICT_SELF = 446

CLOSE_RANGE_CLOEXEC = 1 << 2

PR_GET_DUMPABLE = 3
PR_SET_DUMPABLE = 4
PR_SET_NO_NEW_PRIVS = 38

LANDLOCK_CREATE_RULESET_VERSION = 1 << 0
LANDLOCK_SCOPE_ABSTRACT_UNIX_SOCKET = 1 << 0
LANDLOCK_SCOPE_SIGNAL = 1 << 1

RESOLVE_NO_SYMLINKS = 0x04
RESOLVE_BENEATH = 0x08

TIOCSTI = getattr(termios, "TIOCSTI", 0x5412)

libc = ctypes.CDLL(None, use_errno=True)


class OpenHow(ctypes.Structure):
    _fields_ = [
        ("flags", ctypes.c_uint64),
        ("mode", ctypes.c_uint64),
        ("resolve", ctypes.c_uint64),
    ]


def read_sysctl(name: str) -> str | None:
    path = Path("/proc/sys") / name.replace(".", "/")
    try:
        return path.read_text(encoding="utf-8").strip()
    except OSError:
        return None


def probe_environment() -> dict[str, Any]:
    abi = libc.syscall(SYS_LANDLOCK_CREATE_RULESET, 0, 0, LANDLOCK_CREATE_RULESET_VERSION)
    ll_err = ctypes.get_errno() if abi < 0 else 0
    bwrap_path = shutil.which("bwrap")
    bwrap_ver = None
    if bwrap_path:
        res = subprocess.run([bwrap_path, "--version"], capture_output=True, text=True, check=False)
        bwrap_ver = res.stdout.strip() or res.stderr.strip()
    return {
        "kernel_release": platform.release(),
        "machine": platform.machine(),
        "python_version": platform.python_version(),
        "is_root": os.geteuid() == 0,
        "bwrap_path": bwrap_path,
        "bwrap_version": bwrap_ver,
        "landlock_abi": abi if abi >= 0 else None,
        "landlock_errno": errno.errorcode.get(ll_err, str(ll_err)) if ll_err else None,
        "sysctls": {
            "kernel.yama.ptrace_scope": read_sysctl("kernel.yama.ptrace_scope"),
            "dev.tty.legacy_tiocsti": read_sysctl("dev.tty.legacy_tiocsti"),
            "kernel.unprivileged_userns_clone": read_sysctl("kernel.unprivileged_userns_clone"),
            "kernel.apparmor_restrict_unprivileged_userns": read_sysctl(
                "kernel.apparmor_restrict_unprivileged_userns"
            ),
        },
    }


def probe_dumpable_and_ptrace() -> dict[str, Any]:
    """Compare /proc/<target>/mem ownership and same-UID inspection under PR_SET_DUMPABLE=1 vs 0."""
    results: dict[str, Any] = {}
    for dumpable in (1, 0):
        r_ready, w_ready = os.pipe()
        r_done, w_done = os.pipe()
        pid = os.fork()
        if pid == 0:
            os.close(r_ready)
            os.close(w_done)
            rc = libc.prctl(PR_SET_DUMPABLE, dumpable, 0, 0, 0)
            actual = libc.prctl(PR_GET_DUMPABLE, 0, 0, 0, 0)
            os.write(w_ready, f"{rc},{actual}\n".encode())
            os.close(w_ready)
            os.read(r_done, 16)
            os._exit(0)
        os.close(w_ready)
        os.close(r_done)
        msg = os.read(r_ready, 64).decode().strip()
        os.close(r_ready)

        mem_path = f"/proc/{pid}/mem"
        st = os.stat(mem_path)

        sibling_code = f"""
import ctypes, errno, json, os
libc = ctypes.CDLL(None, use_errno=True)
PTRACE_ATTACH = 16
PTRACE_DETACH = 17
class Iovec(ctypes.Structure):
    _fields_ = [("iov_base", ctypes.c_void_p), ("iov_len", ctypes.c_size_t)]
out = {{}}
try:
    st = os.stat({mem_path!r})
    out["mem_owner_is_root"] = (st.st_uid == 0 and st.st_gid == 0)
    out["mem_mode"] = oct(st.st_mode & 0o777)
except OSError as e:
    out["stat_err"] = errno.errorcode.get(e.errno, str(e.errno))
try:
    fd = os.open({mem_path!r}, os.O_RDONLY)
    os.close(fd)
    out["sibling_open_mem"] = "OK"
except OSError as e:
    out["sibling_open_mem"] = errno.errorcode.get(e.errno, str(e.errno))
rc = libc.ptrace(PTRACE_ATTACH, {pid}, 0, 0)
if rc == 0:
    os.waitpid({pid}, 0)
    libc.ptrace(PTRACE_DETACH, {pid}, 0, 0)
    out["sibling_ptrace_attach"] = "OK"
else:
    err = ctypes.get_errno()
    out["sibling_ptrace_attach"] = errno.errorcode.get(err, str(err))
buf = ctypes.create_string_buffer(8)
local_iov = Iovec(ctypes.cast(buf, ctypes.c_void_p), 8)
remote_iov = Iovec(ctypes.c_void_p(0x1000), 8)
vm_rc = libc.process_vm_readv({pid}, ctypes.byref(local_iov), 1, ctypes.byref(remote_iov), 1, 0)
if vm_rc >= 0:
    out["sibling_process_vm_readv"] = "OK"
else:
    verr = ctypes.get_errno()
    out["sibling_process_vm_readv"] = errno.errorcode.get(verr, str(verr))
print(json.dumps(out))
"""
        sib = subprocess.run([sys.executable, "-c", sibling_code], capture_output=True, text=True, check=False)
        sib_info = json.loads(sib.stdout) if sib.returncode == 0 else {"error": sib.stderr.strip()}

        try:
            fd = os.open(mem_path, os.O_RDONLY)
            os.close(fd)
            parent_open = "OK"
        except OSError as e:
            parent_open = errno.errorcode.get(e.errno, str(e.errno))

        PTRACE_ATTACH = 16
        PTRACE_DETACH = 17
        prc = libc.ptrace(PTRACE_ATTACH, pid, 0, 0)
        if prc == 0:
            os.waitpid(pid, 0)
            libc.ptrace(PTRACE_DETACH, pid, 0, 0)
            parent_ptrace = "OK"
        else:
            perr = ctypes.get_errno()
            parent_ptrace = errno.errorcode.get(perr, str(perr))

        os.write(w_done, b"x")
        os.close(w_done)
        os.waitpid(pid, 0)

        results[f"dumpable_{dumpable}"] = {
            "prctl_rc_actual": msg,
            "proc_mem_owner_is_root": (st.st_uid == 0 and st.st_gid == 0),
            "proc_mem_mode": oct(st.st_mode & 0o777),
            "parent_open_mem": parent_open,
            "parent_ptrace_attach": parent_ptrace,
            "sibling": sib_info,
        }
    return results


def probe_signal_isolation(bwrap_path: str | None, landlock_abi: int | None) -> dict[str, Any]:
    """Test whether a same-UID child can signal its parent across confinement modes."""
    received = {"count": 0}

    def handler(_sig: int, _frame: Any) -> None:
        received["count"] += 1

    old_handler = signal.signal(signal.SIGUSR1, handler)
    ppid = os.getpid()
    out: dict[str, Any] = {}
    try:
        # Case A: unconfined child
        received["count"] = 0
        unconfined_code = (
            f"import os, signal, errno\n"
            f"try:\n"
            f"    os.kill({ppid}, signal.SIGUSR1)\n"
            f"    print('OK')\n"
            f"except OSError as e:\n"
            f"    print(errno.errorcode.get(e.errno, str(e.errno)))\n"
        )
        res = subprocess.run([sys.executable, "-c", unconfined_code], capture_output=True, text=True, check=True)
        out["unconfined_child"] = {
            "kill_result": res.stdout.strip(),
            "parent_received_sigusr1": received["count"],
        }

        # Case B: bwrap --unshare-all (includes --unshare-pid)
        if bwrap_path:
            received["count"] = 0
            bwrap_sig_code = (
                f"import os, signal, errno, json\n"
                f"r = {{'child_pid': os.getpid(), 'child_ppid': os.getppid()}}\n"
                f"try:\n"
                f"    os.kill({ppid}, signal.SIGUSR1)\n"
                f"    r['kill_host_ppid'] = 'OK'\n"
                f"except OSError as e:\n"
                f"    r['kill_host_ppid'] = errno.errorcode.get(e.errno, str(e.errno))\n"
                f"print(json.dumps(r))\n"
            )
            cmd = [
                bwrap_path,
                "--unshare-all",
                "--ro-bind",
                "/",
                "/",
                "--proc",
                "/proc",
                "--dev",
                "/dev",
                sys.executable,
                "-c",
                bwrap_sig_code,
            ]
            res = subprocess.run(cmd, capture_output=True, text=True, check=False)
            if res.returncode == 0:
                info = json.loads(res.stdout)
                info["parent_received_sigusr1"] = received["count"]
                out["bwrap_unshare_all"] = info
            else:
                out["bwrap_unshare_all"] = {"returncode": res.returncode, "stderr": res.stderr.strip()}

        # Case C: Landlock ABI v6 LANDLOCK_SCOPE_SIGNAL (no PID namespace)
        if landlock_abi is not None and landlock_abi >= 6:
            received["count"] = 0
            child_script = f"""
import ctypes, errno, json, os, signal
libc = ctypes.CDLL(None, use_errno=True)
class Attr(ctypes.Structure):
    _fields_ = [("fs", ctypes.c_uint64), ("net", ctypes.c_uint64), ("scoped", ctypes.c_uint64)]
attr = Attr(0, 0, {LANDLOCK_SCOPE_SIGNAL})
fd = libc.syscall({SYS_LANDLOCK_CREATE_RULESET}, ctypes.byref(attr), ctypes.sizeof(attr), 0)
r = {{"ruleset_fd": fd}}
if fd >= 0:
    libc.prctl({PR_SET_NO_NEW_PRIVS}, 1, 0, 0, 0)
    rc = libc.syscall({SYS_LANDLOCK_RESTRICT_SELF}, fd, 0)
    r["restrict_rc"] = rc
    os.close(fd)
try:
    os.kill({ppid}, signal.SIGUSR1)
    r["kill_host_ppid"] = "OK"
except OSError as e:
    r["kill_host_ppid"] = errno.errorcode.get(e.errno, str(e.errno))
print(json.dumps(r))
"""
            res = subprocess.run([sys.executable, "-c", child_script], capture_output=True, text=True, check=True)
            info = json.loads(res.stdout)
            info["parent_received_sigusr1"] = received["count"]
            out["landlock_v6_scope_signal"] = info
        else:
            out["landlock_v6_scope_signal"] = {"skipped": f"host landlock_abi={landlock_abi} < 6"}
    finally:
        signal.signal(signal.SIGUSR1, old_handler)
    return out


def probe_fd_leakage(bwrap_path: str | None, tmpdir: Path) -> dict[str, Any]:
    """Verify whether non-O_CLOEXEC FDs leak across bwrap vs O_CLOEXEC and close_range."""
    if not bwrap_path:
        return {"skipped": "bwrap not installed"}
    secret_file = tmpdir / "outer_taint_ledger.txt"
    secret_file.write_text("TAINT_LEDGER_SECRET_TOKEN\n", encoding="utf-8")

    results: dict[str, Any] = {}
    for label, mode in (
        ("non_cloexec_inherited", "inherit"),
        ("cloexec_default", "cloexec"),
        ("close_range_cloexec", "close_range"),
    ):
        fd = os.open(secret_file, os.O_RDWR)
        try:
            os.set_inheritable(fd, mode in ("inherit", "close_range"))
            fd_code = (
                f"import os, errno, json\n"
                f"r = {{'path_visible': os.path.exists({str(secret_file)!r})}}\n"
                f"try:\n"
                f"    data = os.pread({fd}, 64, 0).decode()\n"
                f"    r['pread_leaked_fd'] = data.strip()\n"
                f"except OSError as e:\n"
                f"    r['pread_leaked_fd'] = errno.errorcode.get(e.errno, str(e.errno))\n"
                f"print(json.dumps(r))\n"
            )
            cmd = [
                bwrap_path,
                "--unshare-all",
                "--clearenv",
                "--ro-bind",
                "/",
                "/",
                "--tmpfs",
                str(tmpdir),
                "--proc",
                "/proc",
                "--dev",
                "/dev",
                sys.executable,
                "-c",
                fd_code,
            ]
            pass_fds = (fd,) if mode in ("inherit", "close_range") else ()

            def _preexec_close_range() -> None:
                rc = libc.syscall(SYS_CLOSE_RANGE, 3, 0xFFFFFFFF, CLOSE_RANGE_CLOEXEC)
                if rc != 0:
                    raise OSError(ctypes.get_errno(), "close_range failed")

            res = subprocess.run(
                cmd,
                pass_fds=pass_fds,
                preexec_fn=_preexec_close_range if mode == "close_range" else None,
                capture_output=True,
                text=True,
                check=False,
            )
            results[label] = (
                json.loads(res.stdout)
                if res.returncode == 0
                else {"returncode": res.returncode, "stderr": res.stderr.strip()}
            )
        finally:
            os.close(fd)
    return results


def probe_abstract_unix_socket(bwrap_path: str | None, landlock_abi: int | None) -> dict[str, Any]:
    """Verify abstract Unix domain socket isolation across netns and Landlock ABI v6."""
    sock_name = f"\0outer_gate_probe_{os.getpid()}"
    srv = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
    srv.bind(sock_name)
    srv.listen(4)
    srv.setblocking(False)
    out: dict[str, Any] = {}

    connect_code = f"""
import errno, json, socket
s = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
try:
    s.connect({sock_name!r})
    print(json.dumps({{"connect": "OK"}}))
except OSError as e:
    print(json.dumps({{"connect": errno.errorcode.get(e.errno, str(e.errno))}}))
finally:
    s.close()
"""
    try:
        if bwrap_path:
            cmd_shared = [
                bwrap_path,
                "--unshare-user",
                "--unshare-pid",
                "--unshare-ipc",
                "--ro-bind",
                "/",
                "/",
                "--proc",
                "/proc",
                "--dev",
                "/dev",
                sys.executable,
                "-c",
                connect_code,
            ]
            res = subprocess.run(cmd_shared, capture_output=True, text=True, check=False)
            out["bwrap_shared_netns"] = (
                json.loads(res.stdout) if res.returncode == 0 else {"stderr": res.stderr.strip()}
            )

            cmd_isolated = [
                bwrap_path,
                "--unshare-all",
                "--ro-bind",
                "/",
                "/",
                "--proc",
                "/proc",
                "--dev",
                "/dev",
                sys.executable,
                "-c",
                connect_code,
            ]
            res = subprocess.run(cmd_isolated, capture_output=True, text=True, check=False)
            out["bwrap_unshare_all_netns"] = (
                json.loads(res.stdout) if res.returncode == 0 else {"stderr": res.stderr.strip()}
            )

        if landlock_abi is not None and landlock_abi >= 6:
            ll_code = f"""
import ctypes, errno, json, os, socket
libc = ctypes.CDLL(None, use_errno=True)
class Attr(ctypes.Structure):
    _fields_ = [("fs", ctypes.c_uint64), ("net", ctypes.c_uint64), ("scoped", ctypes.c_uint64)]
attr = Attr(0, 0, {LANDLOCK_SCOPE_ABSTRACT_UNIX_SOCKET})
fd = libc.syscall({SYS_LANDLOCK_CREATE_RULESET}, ctypes.byref(attr), ctypes.sizeof(attr), 0)
libc.prctl({PR_SET_NO_NEW_PRIVS}, 1, 0, 0, 0)
rc = libc.syscall({SYS_LANDLOCK_RESTRICT_SELF}, fd, 0)
os.close(fd)
s = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
try:
    s.connect({sock_name!r})
    res = "OK"
except OSError as e:
    res = errno.errorcode.get(e.errno, str(e.errno))
finally:
    s.close()
print(json.dumps({{"restrict_rc": rc, "connect": res}}))
"""
            res = subprocess.run([sys.executable, "-c", ll_code], capture_output=True, text=True, check=True)
            out["landlock_v6_scope_abstract_unix"] = json.loads(res.stdout)
        else:
            out["landlock_v6_scope_abstract_unix"] = {"skipped": f"host landlock_abi={landlock_abi} < 6"}
    finally:
        srv.close()
    return out


def probe_pty_tiocsti_and_die_with_parent(bwrap_path: str | None, tmpdir: Path) -> dict[str, Any]:
    """Test TIOCSTI on a PTY, --new-session detachment, and --die-with-parent teardown."""
    out: dict[str, Any] = {}
    master, slave = pty.openpty()
    try:
        try:
            fcntl.ioctl(slave, TIOCSTI, b"X")
            tiocsti_res = "OK"
        except OSError as e:
            tiocsti_res = errno.errorcode.get(e.errno, str(e.errno))
        out["direct_tiocsti_on_pty"] = tiocsti_res

        if bwrap_path:
            for mode, extra in (("without_new_session", []), ("with_new_session", ["--new-session"])):
                r_pipe, w_pipe = os.pipe()
                pid = os.fork()
                if pid == 0:
                    os.close(r_pipe)
                    os.close(master)
                    os.setsid()
                    fcntl.ioctl(slave, termios.TIOCSCTTY, 0)
                    os.dup2(slave, 0)
                    os.dup2(slave, 1)
                    tty_code = (
                        "import os, errno, json\n"
                        "r = {'sid': os.getsid(0)}\n"
                        "try:\n"
                        "    fd = os.open('/dev/tty', os.O_RDWR)\n"
                        "    os.close(fd)\n"
                        "    r['open_dev_tty'] = 'OK'\n"
                        "except OSError as e:\n"
                        "    r['open_dev_tty'] = errno.errorcode.get(e.errno, str(e.errno))\n"
                        "print(json.dumps(r))\n"
                    )
                    cmd = [
                        bwrap_path,
                        "--unshare-all",
                        *extra,
                        "--ro-bind",
                        "/",
                        "/",
                        "--dev",
                        "/dev",
                        "--proc",
                        "/proc",
                        sys.executable,
                        "-c",
                        tty_code,
                    ]
                    res = subprocess.run(cmd, capture_output=True, text=True, check=False)
                    payload = res.stdout.strip() or json.dumps({"stderr": res.stderr.strip()})
                    os.write(w_pipe, payload.encode())
                    os.close(w_pipe)
                    os._exit(0)
                os.close(w_pipe)
                data = os.read(r_pipe, 4096).decode().strip()
                os.close(r_pipe)
                os.waitpid(pid, 0)
                out[mode] = json.loads(data)

            pidfile = tmpdir / "grandchild_alive.marker"
            r_pipe, w_pipe = os.pipe()
            mid_pid = os.fork()
            if mid_pid == 0:
                os.close(r_pipe)
                p = subprocess.Popen(
                    [
                        bwrap_path,
                        "--unshare-all",
                        "--die-with-parent",
                        "--ro-bind",
                        "/",
                        "/",
                        "--bind",
                        str(tmpdir),
                        str(tmpdir),
                        "--proc",
                        "/proc",
                        "--dev",
                        "/dev",
                        sys.executable,
                        "-c",
                        f"import pathlib, time\n"
                        f"pathlib.Path({str(pidfile)!r}).write_text('started')\n"
                        f"time.sleep(30)\n",
                    ]
                )
                os.write(w_pipe, f"{p.pid}\n".encode())
                os.close(w_pipe)
                time.sleep(30)
                os._exit(0)
            os.close(w_pipe)
            bwrap_pid = int(os.read(r_pipe, 64).decode().strip())
            os.close(r_pipe)
            deadline = time.monotonic() + 5.0
            while not pidfile.exists() and time.monotonic() < deadline:
                time.sleep(0.02)
            started = pidfile.exists()
            os.kill(mid_pid, signal.SIGKILL)
            os.waitpid(mid_pid, 0)
            alive_after = True
            deadline = time.monotonic() + 2.0
            while time.monotonic() < deadline:
                try:
                    os.kill(bwrap_pid, 0)
                except ProcessLookupError:
                    alive_after = False
                    break
                time.sleep(0.02)
            out["die_with_parent"] = {
                "grandchild_started": started,
                "bwrap_alive_after_parent_sigkill": alive_after,
            }
    finally:
        os.close(master)
        os.close(slave)
    return out


def probe_openat2_symlink_defense(tmpdir: Path) -> dict[str, Any]:
    """Demonstrate symlink escape on shared bind mount vs openat2(RESOLVE_BENEATH|RESOLVE_NO_SYMLINKS)."""
    outer_secret = tmpdir / "outer_secret.txt"
    outer_secret.write_text("OUTER_CANARY\n", encoding="utf-8")
    workspace = tmpdir / "workspace"
    workspace.mkdir()
    evil_link = workspace / "artifact.json"
    evil_link.symlink_to(outer_secret)
    legit_file = workspace / "legit.json"
    legit_file.write_text('{"ok":true}\n', encoding="utf-8")

    naive_read = evil_link.read_text(encoding="utf-8").strip()

    dir_fd = os.open(workspace, os.O_RDONLY | os.O_DIRECTORY)
    try:
        how = OpenHow(flags=os.O_RDONLY, mode=0, resolve=RESOLVE_BENEATH | RESOLVE_NO_SYMLINKS)
        fd_evil = libc.syscall(
            SYS_OPENAT2, dir_fd, b"artifact.json", ctypes.byref(how), ctypes.sizeof(how)
        )
        evil_err = errno.errorcode.get(ctypes.get_errno(), str(ctypes.get_errno())) if fd_evil < 0 else "OK"
        if fd_evil >= 0:
            os.close(fd_evil)

        fd_dotdot = libc.syscall(
            SYS_OPENAT2, dir_fd, b"../outer_secret.txt", ctypes.byref(how), ctypes.sizeof(how)
        )
        dotdot_err = (
            errno.errorcode.get(ctypes.get_errno(), str(ctypes.get_errno())) if fd_dotdot < 0 else "OK"
        )
        if fd_dotdot >= 0:
            os.close(fd_dotdot)

        fd_legit = libc.syscall(
            SYS_OPENAT2, dir_fd, b"legit.json", ctypes.byref(how), ctypes.sizeof(how)
        )
        legit_res = "OK" if fd_legit >= 0 else errno.errorcode.get(ctypes.get_errno(), str(ctypes.get_errno()))
        if fd_legit >= 0:
            os.close(fd_legit)
    finally:
        os.close(dir_fd)

    return {
        "naive_open_symlink": naive_read,
        "openat2_symlink_escape": evil_err,
        "openat2_dotdot_escape": dotdot_err,
        "openat2_legit_file": legit_res,
    }


def probe_oom_score_adj() -> dict[str, Any]:
    """Verify unprivileged oom_score_adj bounds and child reversibility."""
    code = """
import errno, json, pathlib
p = pathlib.Path('/proc/self/oom_score_adj')
initial = int(p.read_text().strip())
out = {'initial': initial}
for label, val in (
    ('lower_to_neg_100', -100),
    ('raise_to_1000', 1000),
    ('child_reverts_to_initial', initial),
    ('lower_to_neg_1', -1),
):
    try:
        p.write_text(f'{val}\\n')
        out[label] = int(p.read_text().strip())
    except OSError as e:
        out[label] = errno.errorcode.get(e.errno, str(e.errno))
print(json.dumps(out))
"""
    res = subprocess.run([sys.executable, "-c", code], capture_output=True, text=True, check=True)
    return json.loads(res.stdout)


def main() -> None:
    env = probe_environment()
    with tempfile.TemporaryDirectory(prefix="outer_gate_probe_") as td:
        tmpdir = Path(td)
        report = {
            "environment": env,
            "dumpable_and_ptrace": probe_dumpable_and_ptrace(),
            "signal_isolation": probe_signal_isolation(env["bwrap_path"], env["landlock_abi"]),
            "fd_leakage": probe_fd_leakage(env["bwrap_path"], tmpdir),
            "abstract_unix_socket": probe_abstract_unix_socket(env["bwrap_path"], env["landlock_abi"]),
            "pty_tiocsti_and_die_with_parent": probe_pty_tiocsti_and_die_with_parent(
                env["bwrap_path"], tmpdir
            ),
            "openat2_symlink_defense": probe_openat2_symlink_defense(tmpdir),
            "oom_score_adj": probe_oom_score_adj(),
        }
    print(json.dumps(report, indent=2, sort_keys=True))


if __name__ == "__main__":
    main()

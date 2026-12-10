"""Private runner. It must be launched inside the local-execution sandbox."""

import contextlib
import ctypes
import errno
import json
import os
import sys


def restrict_syscalls() -> None:
    # Install after interpreter start. This process needs no child, network,
    # namespace manipulation or kernel facilities beyond ordinary arithmetic.
    seccomp = ctypes.CDLL("libseccomp.so.2", use_errno=True)
    seccomp.seccomp_init.argtypes = (ctypes.c_uint32,)
    seccomp.seccomp_init.restype = ctypes.c_void_p
    seccomp.seccomp_syscall_resolve_name.argtypes = (ctypes.c_char_p,)
    seccomp.seccomp_syscall_resolve_name.restype = ctypes.c_int
    seccomp.seccomp_rule_add.argtypes = (ctypes.c_void_p, ctypes.c_uint32, ctypes.c_int, ctypes.c_uint)
    seccomp.seccomp_load.argtypes = (ctypes.c_void_p,)
    seccomp.seccomp_release.argtypes = (ctypes.c_void_p,)
    context = seccomp.seccomp_init(0x7fff0000)  # SCMP_ACT_ALLOW
    if not context:
        raise RuntimeError("seccomp")
    try:
        for name in (
            "clone", "clone3", "fork", "vfork", "execve", "execveat", "socket", "socketpair",
            "unshare", "setns", "mount", "umount2", "pivot_root", "ptrace", "process_vm_readv",
            "process_vm_writev", "bpf", "perf_event_open", "keyctl", "request_key", "add_key",
            "io_uring_setup", "userfaultfd", "open_by_handle_at",
        ):
            number = seccomp.seccomp_syscall_resolve_name(name.encode())
            if number >= 0 and seccomp.seccomp_rule_add(context, 0x00050000 | errno.EPERM, number, 0) != 0:
                raise RuntimeError("seccomp rule")
        if seccomp.seccomp_load(context) != 0:
            raise RuntimeError("seccomp load")
    finally:
        seccomp.seccomp_release(context)


def main() -> None:
    os.environ.clear()
    request = json.load(sys.stdin)
    restrict_syscalls()
    scope = {"inputs": request["inputs"]}
    try:
        if request.get("battle_rows"):
            with open("/battle.json", encoding="utf-8") as stream:
                scope["inputs"]["battle_rows"] = json.load(stream)
        with contextlib.redirect_stdout(sys.stderr):
            exec(compile(request["code"], "<calculation>", "exec"), scope)
        result = scope.get("result")
        if not isinstance(result, dict) or not result:
            raise ValueError("请令 result 为非空、可序列化的字典")
        print(json.dumps({"result": result, "execution": "isolated_python"}, ensure_ascii=False, allow_nan=False))
    except Exception as exc:
        print(json.dumps({"error": f"{type(exc).__name__}: {str(exc)[:200]}"}, ensure_ascii=False))


if __name__ == "__main__":
    main()

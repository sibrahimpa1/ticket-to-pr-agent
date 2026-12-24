"""Runs inside the sandboxed process, before pytest and before any code the agent wrote.

    python sandbox_boot.py <pytest arguments>      (started by sandbox.py, never by hand)

An audit hook can't be removed once it is set. From here on this process and everything it imports may
read the repo copy and the Python installation, write only to the repo copy and its own temp folder,
and may not open a connection, look up a host, start a process or load a C library through ctypes.
"""
import os
import sys


def _install():
    home = os.path.realpath(os.environ["HOME"])
    cwd = os.path.realpath(os.getcwd())
    log = os.dup(2)  # pytest captures fd 2 later; this copy still reaches the harness
    try:
        import resource
        for name, soft in (("RLIMIT_CPU", int(os.environ.get("PATCHBAY_CPU_SECONDS", "60"))), ("RLIMIT_FSIZE", 20 * 2 ** 20),
                           ("RLIMIT_NOFILE", 256), ("RLIMIT_CORE", 0), ("RLIMIT_AS", 2 * 2 ** 30)):
            try:
                hard = resource.getrlimit(getattr(resource, name))[1]
                cap = soft if hard == resource.RLIM_INFINITY else min(soft, hard)
                resource.setrlimit(getattr(resource, name), (cap, cap))
            except (ValueError, OSError, AttributeError):
                pass  # not enforceable on this system (macOS has no RLIMIT_AS)
    except ImportError:
        pass

    real, join, sep = os.path.realpath, os.path.join, os.sep
    fsdecode, isint = os.fsdecode, lambda x: isinstance(x, int)
    write_roots = (home, cwd)
    pythons = {real(p) for p in (sys.prefix, sys.base_prefix, sys.exec_prefix, sys.base_exec_prefix) if p}
    libs = {real(p) for p in sys.path if p and os.path.basename(p) in ("site-packages", "dist-packages")}
    # an editable install puts the service's own folder on sys.path: neither importable nor readable here
    sys.path[:] = [p for p in sys.path if p and (real(p) in libs or any(real(p).startswith(r + os.sep) for r in pythons))]
    read_roots = tuple(set(write_roots) | pythons | libs | {"/usr/lib", "/usr/share", "/usr/local/lib", "/lib", "/lib64", "/System/Library"})
    read_files = {"/dev/null", "/dev/urandom", "/dev/random", "/etc/localtime", "/private/etc/localtime", "/etc/mime.types", "/etc/os-release",
                  real(__file__)}  # this file: pytest prints it in a traceback
    write_flags = os.O_WRONLY | os.O_RDWR | os.O_CREAT | os.O_TRUNC | os.O_APPEND
    write_log = os.write
    busy = []

    def under(path, roots):
        return any(path == r or path.startswith(r.rstrip(sep) + sep) for r in roots)

    def deny(what):
        write_log(log, ("patchbay-sandbox: " + what[:200].replace("\n", " ") + "\n").encode("utf-8", "replace"))
        raise PermissionError("blocked by the sandbox: " + what)

    def check(path, writing, verb):
        if path is None or isint(path):
            return
        name = fsdecode(path)
        full = real(join(cwd, name))
        if writing:
            if full != "/dev/null" and not under(full, write_roots):
                deny(verb + " " + name)
        elif full not in read_files and name not in read_files and not under(full, read_roots):
            deny(verb + " " + name)

    one = {"os.remove", "os.rmdir", "os.mkdir", "os.chmod", "os.chown", "os.truncate", "os.utime", "os.setxattr", "os.chflags", "os.mkfifo", "os.mknod",
           "shutil.rmtree"}
    two = {"os.rename", "os.link", "os.symlink", "shutil.move"}
    process = {"os.system", "os.exec", "os.posix_spawn", "os.spawn", "os.startfile", "os.fork", "os.forkpty", "os.kill", "os.killpg", "pty.spawn",
               "subprocess.Popen"}

    def hook(event, args):
        if busy:
            return
        if event.startswith("socket.") and event != "socket.__new__":
            deny("network " + event[7:] + " " + " ".join(str(a) for a in args[1:] if a is not None))
        if event in process:
            deny("process " + event)
        if event == "ctypes.dlopen" and args and args[0]:
            deny("library " + str(args[0]))
        busy.append(1)
        try:
            if event == "open":
                path, mode, flags = (tuple(args) + (None, None, None))[:3]
                writing = bool((flags or 0) & write_flags) if flags is not None else any(c in (mode or "") for c in "wax+")
                check(path, writing, "write" if writing else "read")
            elif event in one:
                check(args[0], True, event)
            elif event in two:
                check(args[0], True, event)
                check(args[1], True, event)
            elif event in ("os.listdir", "os.scandir", "os.chdir"):
                check(args[0] if args else None, False, event)
        finally:
            busy.pop()

    sys.addaudithook(hook)


def main():
    here = os.path.dirname(os.path.abspath(__file__))
    sys.path[:] = [p for p in sys.path if os.path.abspath(p or ".") != here]
    _install()
    sys.path.insert(0, os.getcwd())
    sys.argv = ["pytest", *sys.argv[1:]]
    try:
        import pytest
    except ImportError as e:
        sys.stderr.write(f"{e}\n")
        return 1
    return int(pytest.main())


if __name__ == "__main__":
    code = main()
    sys.stdout.flush()
    sys.exit(code)

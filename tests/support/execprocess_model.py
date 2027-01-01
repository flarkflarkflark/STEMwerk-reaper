#!/usr/bin/env python3
"""Faithful model of reaper.ExecProcess on Linux (reports 33/34).

usage: execprocess_model.py <timeout_ms> <command line>

* NO shell: the line is split on spaces; double and single quotes group; nothing
  is expanded and no backslash escape exists (probes T1/V5/W4 of report 33).
* Platform (env EXECPROC_PLATFORM): "linux" (default) = the program is looked up on PATH;
  "macos" = NO PATH search: a program name without a slash never starts and the whole
  result is "-999" (maintainer probes on REAPER/macOS, M1 and Intel:
  ExecProcess("echo hi") -> "-999"; ExecProcess("/bin/sh -c 'echo a; echo b'") works;
  ExecProcess("/bin/echo a;echo b") -> "a;echo b", i.e. no shell either).
* stdout and stderr share the capture pipe; the call waits for the process.
* Linux starts the invoked program with fd 0 genuinely closed (native REAPER 7.84).
  EXECPROC_STDIN=devnull retains the earlier open-stdin control. Other platform
  models retain their observed behavior; no macOS closed-stdin claim is made.
* timeout > 0 and the process is still running: it is terminated, result -1005.
  timeout 0: wait forever.  timeout -1/-2: do not wait, result -1004.
Prints  "<rc>\n<captured output>"  exactly like ExecProcess returns it.
"""
import os, signal, subprocess, sys, time


def launch(argv, **kwargs):
    if (os.environ.get("EXECPROC_PLATFORM", "linux") != "linux"
            or os.environ.get("EXECPROC_STDIN") == "devnull"):
        return subprocess.Popen(argv, stdin=subprocess.DEVNULL, **kwargs)
    # Close stdin only in an isolated launcher, after Popen has installed capture.
    # No preexec_fn in the runner; exec preserves literal argv and the child PID.
    readfd, writefd = os.pipe()
    try:
        try:
            proc = subprocess.Popen(
                [sys.executable, "-I", "-S", "-B", os.path.abspath(__file__),
                 "--linux-child", str(writefd), *argv],
                stdin=subprocess.DEVNULL, pass_fds=(writefd,), **kwargs)
        finally:
            os.close(writefd)
        error = os.read(readfd, 65536)
    finally:
        os.close(readfd)
    if error:
        proc.wait()
        raise OSError(error.decode("utf-8", errors="replace"))
    return proc


def linux_child():
    errorfd = int(sys.argv[2])
    os.set_inheritable(errorfd, False)  # EOF on successful exec; no target FD leak.
    try:
        os.close(0)
        os.execvp(sys.argv[3], sys.argv[3:])
    except OSError as exc:
        os.write(errorfd, str(exc).encode("utf-8", errors="replace"))
        os._exit(1)


def tokenize(cmd):
    toks, i, n = [], 0, len(cmd)
    while i < n:
        while i < n and cmd[i].isspace():
            i += 1
        if i >= n:
            break
        tok = ""
        while i < n and not cmd[i].isspace():
            c = cmd[i]
            if c in "\"'":
                j = cmd.find(c, i + 1)
                if j < 0:
                    raise ValueError("unterminated quote")
                tok += cmd[i + 1:j]
                i = j + 1
            else:
                tok += c
                i += 1
        toks.append(tok)
    return toks


def main():
    timeout_ms = int(sys.argv[1])
    cmd = sys.argv[2]
    argv = tokenize(cmd)
    if os.environ.get("EXECPROC_PLATFORM", "linux") == "macos" and argv and "/" not in argv[0]:
        sys.stdout.write("-999")
        return
    log = os.environ.get("EXECPROC_MODEL_LOG")
    if log:
        with open(log, "a", encoding="utf-8", errors="replace") as f:
            f.write(repr(argv) + "\n")
    try:
        if timeout_ms < 0:
            launch(argv, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
                   start_new_session=True)
            sys.stdout.write("-1004\n")
            return
        p = launch(argv, stdout=subprocess.PIPE, stderr=subprocess.STDOUT)
    except OSError as e:
        sys.stdout.write("-1\n%s\n" % e)
        return
    # wait for the process itself (not for pipe EOF): terminate it at the timeout
    deadline = None if timeout_ms == 0 else time.monotonic() + timeout_ms / 1000.0
    import threading
    chunks = []
    t = threading.Thread(target=lambda: chunks.append(p.stdout.read()), daemon=True)
    t.start()
    # like the real call, wait for the process AND for the capture pipe to reach EOF
    # (a background child that keeps stdout open keeps the call blocked until the timeout)
    while p.poll() is None or t.is_alive():
        if deadline is not None and time.monotonic() >= deadline:
            p.send_signal(signal.SIGTERM)
            try:
                p.wait(2)
            except subprocess.TimeoutExpired:
                p.kill()
                p.wait()
            sys.stdout.write("-1005\n")
            t.join(0.2)
            sys.stdout.flush()
            return
        time.sleep(0.002)
    out = chunks[0] if chunks else b""
    sys.stdout.write("%d\n" % p.returncode)
    sys.stdout.flush()
    sys.stdout.buffer.write(out)


if __name__ == "__main__":
    if sys.argv[1:2] == ["--linux-child"]:
        linux_child()
    else:
        main()

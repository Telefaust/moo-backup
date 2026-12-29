"""Forward termination of the public Backup PID to its workers, then reap them."""
import ctypes
import os
import signal
import subprocess
import sys
import tempfile


def supervise(argv):
    # PR_SET_CHILD_SUBREAPER: wait for tee and orphaned pipeline members as well.
    if ctypes.CDLL(None, use_errno=True).prctl(36, 1, 0, 0, 0):
        raise OSError(ctypes.get_errno(), "Cannot supervise backup processes")
    group = None
    cancelled = 0

    def terminate(signum, frame):
        nonlocal cancelled
        if cancelled:
            return
        cancelled = signum
        if group:
            forward()

    def forward():
        try:
            # Background commands may inherit ignored INT. Use TERM for the worker.
            os.killpg(group, signal.SIGTERM)
        except ProcessLookupError:
            pass

    for sig in (signal.SIGTERM, signal.SIGHUP, signal.SIGINT):
        signal.signal(sig, terminate)
    # Never signal the caller's shell or any other job in its process group.
    leader = os.getpgrp() == os.getpid()
    inherited = ()
    if "SITE_EVENT_FD" in os.environ:
        value = os.environ["SITE_EVENT_FD"]
        if not value.isascii() or not value.isdecimal() or len(value) > 9 or int(value) < 3:
            return 77
        try:
            os.fstat(int(value))
        except OSError:
            return 77
        inherited = (int(value),)
    worker = subprocess.Popen(["bash", *argv], pass_fds=inherited, start_new_session=not leader,
                              env=dict(os.environ, MOO_SUPERVISOR_PID=str(os.getpid())))
    for fd in inherited:
        os.close(fd)
    group = os.getpid() if leader else worker.pid
    if cancelled:
        forward()
    status = worker.wait()
    while True:
        try:
            os.wait()
        except ChildProcessError:
            break
    if cancelled:
        return 128 + cancelled
    return status if status >= 0 else 128 - status


if __name__ == "__main__":
    # Interrupted tar/pv pipelines can leave FIFOs and diagnostic files behind.
    # Only clean the private workspace after all descendants have exited.
    with tempfile.TemporaryDirectory(prefix="moo-backup-") as work:
        os.environ["TMPDIR"] = work
        sys.exit(supervise(sys.argv[1:]))

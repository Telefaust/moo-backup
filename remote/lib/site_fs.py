"""Linux helpers for the site coordination protocol. No Moodle configuration needed."""
import ctypes
import errno
import hashlib
import json
import os
from pathlib import Path
import stat
import struct
import subprocess
import sys
import tempfile
import time
from contextlib import ExitStack


MARKERS = ("backup-notice.json", "climaintenance.html")


def receipt(path, create=False):
    # Private to the backup account, outside Moodledata and backup archives.
    directory = Path(os.environ.get("XDG_STATE_HOME") or Path.home() / ".local/state") / "moo-backup"
    if not directory.is_absolute():
        raise ValueError("An absolute state directory is required")
    if create:
        directory.mkdir(mode=0o700, parents=True, exist_ok=True)
    if directory.exists():
        info = directory.lstat()
        if not stat.S_ISDIR(info.st_mode) or info.st_uid != os.geteuid() or info.st_mode & 0o077:
            raise ValueError("Unsafe marker state directory")
    key = hashlib.sha256(os.fsencode(path.parent.resolve() / path.name)).hexdigest()
    return directory / (key + ".json")


def remember(path, token, phase="published", previous=None):
    dest = receipt(path, create=True)
    record = dict(identity=token, created=int(time.time()), nonce=os.urandom(16).hex(),
                  operation=os.getenv("MOO_BACKUP_OPERATION") or os.urandom(16).hex())
    if previous is not None:
        if previous["identity"] != token:
            raise ValueError("Marker receipt mismatch")
        record = dict(previous)
    record.update(phase=phase, updated=int(time.time()))
    fd, tmp = tempfile.mkstemp(dir=str(dest.parent))
    try:
        with os.fdopen(fd, "w") as out:
            json.dump(record, out)
            out.flush()
            os.fsync(out.fileno())
        os.replace(tmp, dest)
        directory = os.open(dest.parent, os.O_RDONLY | os.O_DIRECTORY)
        try:
            os.fsync(directory)
        finally:
            os.close(directory)
        return record
    except BaseException:
        Path(tmp).unlink(missing_ok=True)
        raise


def inspect_marker(path):
    result = {"name": path.name, "owned": False}
    try:
        info = path.lstat()
    except FileNotFoundError:
        return None
    if not stat.S_ISREG(info.st_mode):
        return result
    try:
        record = json.loads(receipt(path).read_text(encoding="utf-8"))
        phase = record.get("phase", "published")  # Legacy receipts still require identity + confirmation.
        if record["identity"] == identity(path) and phase in ("published", "removing", "pending"):
            result["phase"] = phase
            if phase == "pending":
                # The publisher did not confirm the rename. Do not offer automatic removal.
                return result
            key = (record["nonce"] + record["identity"] + str(info.st_ctime_ns)).encode()
            result.update(owned=True, created=int(record["created"]),
                          confirmation=hashlib.sha256(key).hexdigest())
    except (OSError, KeyError, TypeError, ValueError):
        pass
    return result


def recover(root, clear=None):
    # The usual site_lock_run refuses existing markers. Take both locks here
    # in protocol order and never accept a caller-provided filesystem path.
    with ExitStack() as stack:
        for name in (".moo-operation.lock", ".quiz-start.lock"):
            fd = os.open(root / name, os.O_WRONLY | os.O_NOFOLLOW | os.O_NONBLOCK)
            stack.callback(os.close, fd)
            if not stat.S_ISREG(os.fstat(fd).st_mode):
                raise ValueError("Invalid lock file")
            if lock(fd, root):
                return 75
        if clear is None:
            entries = [inspect_marker(root / name) for name in MARKERS]
            print(json.dumps({"dataroot": str(root), "markers": [e for e in entries if e]}))
        else:
            name, confirmation = clear
            if name not in MARKERS:
                raise ValueError("Unknown marker")
            path = root / name
            entry = inspect_marker(path)
            if not entry or entry.get("confirmation") != confirmation:
                raise ValueError("Marker not owned or changed. Inspect again.")
            remove_tracked(path, json.loads(receipt(path).read_text())["identity"])
            print("Removed " + name)
        return 0


def filesystem(root):
    return subprocess.check_output(
        ["findmnt", "-n", "-o", "FSTYPE", "-T", str(root)], text=True
    ).strip()


def is_smb(kind):
    return kind in ("cifs", "smb3")


def identity(path):
    with os.fdopen(os.open(path, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK), "rb") as f:
        info = os.fstat(f.fileno())
        if not stat.S_ISREG(info.st_mode):
            raise ValueError("Invalid marker type")
        digest = hashlib.sha256()
        for chunk in iter(lambda: f.read(65536), b""):
            digest.update(chunk)
        return f"{info.st_dev}:{info.st_ino}:{digest.hexdigest()}"


def rename_new(src, dst):
    libc = ctypes.CDLL(None, use_errno=True)
    if not hasattr(libc, "renameat2"):
        raise OSError(errno.ENOSYS, "renameat2 unavailable")
    # AT_FDCWD, RENAME_NOREPLACE. Never fall back to replacing the destination.
    if libc.renameat2(-100, os.fsencode(src), -100, os.fsencode(dst), 1):
        code = ctypes.get_errno()
        raise OSError(code, os.strerror(code), str(dst))


def publish(path, data, track=False):
    if not data:
        raise ValueError("Empty marker")
    smb = is_smb(filesystem(path.parent))
    prefix = ".moo-maintenance." if path.name == "climaintenance.html" else ".backup-notice."
    fd, tmp = tempfile.mkstemp(dir=str(path.parent), prefix=prefix)
    try:
        with os.fdopen(fd, "wb") as out:
            out.write(data)
            if not smb:
                os.fchmod(out.fileno(), 0o644)
        token = identity(tmp)
        if track:
            # Never overwrite the previous owner's receipt on a duplicate publish.
            if os.path.lexists(path):
                raise FileExistsError(str(path))
            intent = remember(path, token, "pending")
        rename_new(tmp, path)
        if track:
            if identity(path) != token:
                raise ValueError("Cannot confirm marker identity after publication")
            remember(path, token, "published", intent)
    except BaseException:
        try:
            os.unlink(tmp)
        except FileNotFoundError:
            pass
        raise
    return token


def remove_owned(path, token):
    if identity(path) != token:
        raise ValueError(f"Marker changed, retained: {path}")
    path.unlink()


def remove_tracked(path, token):
    record = json.loads(receipt(path).read_text(encoding="utf-8"))
    if not isinstance(record, dict) or record.get("phase", "published") not in ("published", "removing"):
        raise ValueError("Unconfirmed marker receipt")
    if record.get("identity") != token or identity(path) != token:
        raise ValueError("Marker or receipt changed, retained")
    removing = remember(path, token, "removing", record)
    remove_owned(path, token)
    remember(path, token, "removed", removing)


def local_conflict(info, lines):
    dev = info.st_dev
    key = f"{os.major(dev):02x}:{os.minor(dev):02x}:{info.st_ino}"
    for line in lines:
        fields = line.split()
        if (len(fields) >= 8 and fields[1] == "FLOCK" and fields[3] in ("READ", "WRITE")
                and fields[5] == key):
            return True
    return False


def confirmed_conflict(fd, root):
    import fcntl
    try:
        with open("/proc/locks", encoding="ascii") as locks:
            if local_conflict(os.fstat(fd), locks):
                return True
    except OSError:
        pass
    # Linux LP64 struct flock. Query only after failed acquisition.
    if struct.calcsize("l") == 8 and is_smb(filesystem(root)):
        query = struct.pack("hhqqi", fcntl.F_WRLCK, os.SEEK_SET, 0, 0, 0)
        result = fcntl.fcntl(fd, fcntl.F_GETLK, query)
        return struct.unpack_from("h", result)[0] in (fcntl.F_RDLCK, fcntl.F_WRLCK)
    return False


def lock(fd, root):
    import fcntl
    # The parent Bash process keeps the same open file description.
    try:
        fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
    except OSError as exc:
        if exc.errno == errno.EAGAIN or (
                exc.errno == errno.EACCES and confirmed_conflict(fd, root)):
            return 75
        raise
    return 0


def probe(root):
    directory = Path(tempfile.mkdtemp(prefix=".backup-notice.", dir=str(root)))
    path = directory / "probe"
    try:
        token = publish(path, b"ready")
        try:
            subprocess.run(["php", "-r",
                            'exit(file_get_contents($argv[1]) === "ready" ? 0 : 1);',
                            str(path)], check=True)
            try:
                publish(path, b"other")
            except FileExistsError:
                pass
            else:
                raise ValueError("RENAME_NOREPLACE ignored")
        finally:
            remove_owned(path, token)
    finally:
        directory.rmdir()


def main(args):
    action, name, *extra = args
    if sys.version_info < (3, 8):
        raise ValueError("Python 3.8+ required")
    path = Path(name)
    if action == "lock":
        return lock(int(extra[0]), path)
    if action == "marker-status" and not extra:
        return recover(path)
    if action == "clear-marker" and len(extra) == 2:
        return recover(path, extra)
    track = os.getenv("MOO_TRACK_MARKERS") == "1" and path.name in MARKERS
    if action == "publish":
        print(publish(path, sys.stdin.buffer.read(), track))
    elif action == "verify":
        if len(extra) != 1 or identity(path) != extra[0]:
            raise ValueError("Marker changed or ownership unknown")
    elif action == "remove":
        if track:
            remove_tracked(path, extra[0])
        else:
            remove_owned(path, extra[0])
    elif action == "probe":
        probe(path)
        print(filesystem(path))
    else:
        raise ValueError("Unknown filesystem operation")
    return 0


if __name__ == "__main__":
    try:
        sys.exit(main(sys.argv[1:]))
    except (OSError, ValueError, subprocess.SubprocessError) as error:
        print(f"Site filesystem: {error}", file=sys.stderr)
        sys.exit(77 if sys.argv[1:2] == ["lock"] else 1)

"""Prepare all selected trees before replacing any live files (Linux, Python 3.8+)."""

import hashlib
import fnmatch
import json
import os
import re
import shutil
import subprocess
import sys
import tarfile
import tempfile
from contextlib import ExitStack
from dataclasses import dataclass
from datetime import datetime
from pathlib import Path, PurePosixPath

if __package__:
    from .restore_components import local_inventory, select
    from .restore_config import env_values, decode, literals, update
    from .restore_state import PreviousState
else:
    from restore_components import local_inventory, select
    from restore_config import env_values, decode, literals, update
    from restore_state import PreviousState


# Root entries belong to the live site, even when restoring a legacy archive.
SITE_FILES = (".moo-operation.lock", ".quiz-start.lock", "backup-notice.json",
              ".backup-notice.*", "climaintenance.html", ".moo-maintenance.*")


def populated_target(path, key):
    return any(key != "moodledata" or not any(fnmatch.fnmatchcase(child.name, pattern)
               for pattern in SITE_FILES) for child in path.iterdir())


@dataclass
class Tree:
    key: str
    target: Path
    method: str
    stage_parent: Path
    populated: bool
    previous: Path = None
    staged: Path = None
    size: int = 0
    root: str = ""
    identity: tuple = None


def identity(path):
    try:
        info = path.stat()
    except FileNotFoundError:
        return None
    return info.st_dev, info.st_ino


def overlap(a, b):
    if a == b or a in b.parents or b in a.parents:
        return True
    # Bind mounts can expose the same directory through unrelated absolute paths.
    left, right = identity(a), identity(b)
    return bool((left and (left == right or any(identity(p) == left for p in b.parents)))
                or (right and any(identity(p) == right for p in a.parents)))


def mounts():
    result = set()
    with open("/proc/self/mountinfo", encoding="utf-8", errors="surrogateescape") as stream:
        for line in stream:
            path = re.sub(r"\\([0-7]{3})", lambda m: chr(int(m[1], 8)), line.split()[4])
            result.add(Path(path))
    return result


def existing(path):
    while not path.exists():
        if path == path.parent:
            raise ValueError("No accessible parent for " + str(path))
        path = path.parent
    return path


def is_cifs(path):
    return subprocess.check_output(
        ["stat", "-f", "-c", "%T", "--", str(existing(path))], text=True
    ).strip() in {"cifs", "smb2", "smb3"}


def protected_paths(folder):
    manifest = json.loads((folder / "manifest.json").read_text(encoding="utf-8"))
    extra = manifest.get("extra") or {}
    settings = env_values(Path(__file__).parent / "moodle-backup.env")
    data = [manifest.get("dataroot"), os.getenv("MOO_SITE_ROOT")]
    for root in (os.getenv("MOO_WEBROOT"), settings.get("BACKUPER_LOCATION"), settings.get("MOODLE_ROOT")):
        if root and Path(root).is_absolute():
            try:
                entry = literals((Path(root) / "config.php").read_text(encoding="utf-8")).get("dataroot")
            except (FileNotFoundError, PermissionError):
                continue
            if entry:
                data.append(decode(entry["value"]))
    return {
        "moodlecode": [manifest.get("dirroot"), os.getenv("MOO_WEBROOT"),
                       settings.get("BACKUPER_LOCATION"), settings.get("MOODLE_ROOT")],
        "moodledata": data,
        "extracode": [extra.get("code_path"), os.getenv("MOO_EXTRA_CODE"), settings.get("BACKUPER_EXTRA_CODE")],
        "extradata": [extra.get("data_path"), os.getenv("MOO_EXTRA_DATA"), settings.get("BACKUPER_EXTRA_DATA")],
    }


def plan(folder, paths, keep, stamp=None, protected=None):
    mounted = mounts()
    site = Path(os.environ["MOO_SITE_ROOT"]).resolve() if os.environ.get("MOO_SITE_ROOT") else None
    stamp = stamp or datetime.now().strftime("%Y%m%d-%H%M%S")
    trees = []
    for key, raw in paths.items():
        path = Path(raw)
        if not path.is_absolute() or path.is_symlink() or ".." in path.parts:
            raise ValueError("Unsafe target: " + raw)
        path = path.resolve()
        for other, candidates in (protected or {}).items():
            if other != key and any(raw and Path(raw).is_absolute() and overlap(path, Path(raw).resolve())
                                    for raw in candidates):
                raise ValueError(f"{key} overlaps protected {other}: {path}")
        if site and key != "moodledata" and overlap(path, site):
            raise ValueError("Restore target overlaps the site lock directory: " + raw)
        if site and key == "moodledata" and path != site:
            raise ValueError("Moodledata differs from locked dataroot")
        if (path == path.parent or overlap(path, folder) or path in Path(__file__).resolve().parents
                or any(overlap(t.target, path) for t in trees)):
            raise ValueError("Root, overlapping target or backup directory: " + raw)
        if any(path in m.parents for m in mounted):
            raise ValueError("Nested mount under " + raw)
        parent = existing(path.parent)
        can_create = parent.is_dir() and os.access(parent, os.W_OK | os.X_OK)
        if path.exists():
            if not path.is_dir() or not os.access(path, os.R_OK | os.W_OK | os.X_OK):
                raise ValueError("Directory not accessible: " + raw)
        elif not can_create:
            raise ValueError("Cannot create " + raw)
        sticky = parent.stat().st_mode & 0o1000
        movable = not sticky or not path.exists() or os.geteuid() in (0, parent.stat().st_uid, path.stat().st_uid)
        rename = key.endswith("code") and can_create and movable and path not in mounted and not path.is_mount()
        base = parent if can_create and path not in mounted else Path(os.getenv("TMPDIR") or "/tmp").resolve()
        if not rename and is_cifs(path):
            base = Path(tempfile.gettempdir()).resolve()
            if is_cifs(base):
                raise ValueError("Set TMPDIR to a local filesystem for CIFS restore")
        tree = Tree(key, path, "rename" if rename else "rsync", base,
                    path.exists() and populated_target(path, key))
        tree.identity = identity(path)
        if path.exists() and (rename or keep):
            base = path.parent if can_create else Path.home().resolve()
            name = path.name if can_create else key + "-" + path.name
            tree.previous = base / (name + ".pre-restore-" + stamp)
        trees.append(tree)
    for t in trees:
        if not t.stage_parent.is_dir() or not os.access(t.stage_parent, os.W_OK | os.X_OK):
            raise ValueError("Cannot stage files in " + str(t.stage_parent))
        if (t.stage_parent == folder or folder in t.stage_parent.parents or
                any(t.stage_parent == x.target or x.target in t.stage_parent.parents for x in trees)):
            raise ValueError("Temporary directory inside a target. Set TMPDIR outside it.")
        if t.previous and (os.path.lexists(t.previous) or overlap(t.previous, folder)
                           or any(x is not t and x.previous == t.previous for x in trees)
                           or any(overlap(t.previous, x.target) for x in trees)
                           or not os.access(t.previous.parent, os.W_OK | os.X_OK)):
            raise ValueError("Cannot reserve " + str(t.previous))
    return trees


def inspect_archive(archive):
    root = ""
    size = 0
    links = set()
    with open(archive, "rb") as stream, tarfile.open(fileobj=stream, mode="r|gz") as tar:
        for entry in tar:
            p = PurePosixPath(entry.name)
            if not p.parts or p.is_absolute() or ".." in p.parts:
                raise ValueError("Unsafe archive path in " + str(archive))
            root = root or p.parts[0]
            if p.parts[0] != root or (len(p.parts) == 1 and not entry.isdir()):
                raise ValueError("Expected one top-level directory in " + str(archive))
            if any(parent in links for parent in p.parents) or p in links:
                raise ValueError("Archive entry below a symlink: " + entry.name)
            if entry.issym() or entry.islnk():
                dest = (p.parent if entry.issym() else PurePosixPath()) / entry.linkname
                dest = PurePosixPath(os.path.normpath(str(dest)))
                if not dest.parts or dest.parts[0] != root:
                    raise ValueError("External archive link: " + entry.name)
                if entry.issym():
                    links.add(p)
            elif not (entry.isfile() or entry.isdir()):
                raise ValueError("Unsupported archive member: " + entry.name)
            size += 4096 + ((entry.size + 4095) // 4096) * 4096
    if not root:
        raise ValueError("Empty archive: " + str(archive))
    return root, size


def tree_size(path):
    def fail(error):
        raise error
    total = 0
    for base, dirs, files in os.walk(path, onerror=fail):
        total += 4096 * (len(dirs) + len(files) + 1)
        for name in files:
            total += (Path(base) / name).lstat().st_size
    return total


def check_space(trees, state=None):
    devices = {}

    def reserve(path, size):
        base = existing(path)
        dev = base.stat().st_dev
        devices.setdefault(dev, [base, 0])[1] += size

    if state:
        reserve(state.directory.parent, state.estimate_bytes())
    for tree in trees:
        reserve(tree.stage_parent, tree.size)
        if tree.method == "rsync":
            reserve(tree.target, tree.size)
            if tree.previous:
                reserve(tree.previous.parent, tree_size(tree.target))
    for base, needed in devices.values():
        free = shutil.disk_usage(base).free
        print(f"Space on {base}: estimated {needed} bytes, free {free}", flush=True)
        if needed > free:
            raise ValueError("Insufficient space on " + str(base))


def sync(source, target, replace=False, moodledata=False):
    args = ["rsync", "-aH", "--checksum"]
    if is_cifs(target):
        args += ["--no-times", "--no-perms", "--no-owner", "--no-group"]
    if moodledata:
        # Excluded entries are also protected from --delete-after on the receiver.
        args.extend("--exclude=/" + name for name in SITE_FILES)
    if replace:
        args += ["--delete-after", "--no-perms", "--no-owner", "--no-group", "--omit-dir-times"]
    subprocess.run(args + ["--", str(source) + "/", str(target) + "/"], check=True)


def publish(trees, keep):
    # Complete every requested copy before the first live tree is changed.
    for t in trees:
        if t.method == "rsync" and t.previous:
            t.previous.mkdir(mode=0o700)
            sync(t.target, t.previous, moodledata=t.key == "moodledata")
            print("Previous files:", t.previous, flush=True)
    swapped = []
    try:
        for t in trees:
            if t.method == "rename":
                t.target.parent.mkdir(parents=True, exist_ok=True)
                if t.previous:
                    if os.path.lexists(t.previous):
                        raise ValueError("Backup name in use: " + str(t.previous))
                    t.target.rename(t.previous)
                swapped.append(t)
                t.staged.rename(t.target)
                if keep and t.previous:
                    print("Previous files:", t.previous, flush=True)
        for t in trees:
            if t.method == "rsync":
                t.target.mkdir(parents=True, exist_ok=True)
                sync(t.staged, t.target, replace=True, moodledata=t.key == "moodledata")
    except Exception:
        for t in reversed(swapped):
            if t.target.exists() and not t.staged.exists():
                t.target.rename(t.staged)
            if t.previous:
                t.previous.rename(t.target)
        raise
    if not keep:
        for t in swapped:
            if t.previous:
                shutil.rmtree(t.previous)


def restore(folder, trees, keep, dry, config, state=None, replace_url=False):
    for t in trees:
        print("Checking", t.key, flush=True)
        t.root, t.size = inspect_archive(folder / (t.key + ".tar.gz"))
    check_space(trees, state)
    with ExitStack() as stack:
        for t in trees:
            temp = stack.enter_context(tempfile.TemporaryDirectory(prefix=".moo-stage-", dir=t.stage_parent))
            archive = folder / (t.key + ".tar.gz")
            print("Staging", t.key, flush=True)
            subprocess.run(["tar", "-xzf", str(archive), "-C", temp], check=True)
            t.staged = Path(temp) / t.root
            if t.staged.is_symlink() or not t.staged.is_dir():
                raise ValueError("Invalid staged directory: " + t.key)
            if t.key == "moodlecode":
                if replace_url and not any(
                    (base / "admin/tool/replace/cli/replace.php").is_file()
                    for base in (t.staged, t.staged / "public")
                ):
                    raise ValueError("Missing Moodle URL replacement CLI in staged code")
                cfg = t.staged / "config.php"
                if cfg.is_symlink() or not cfg.is_file() or cfg.stat().st_nlink != 1:
                    raise ValueError("Expected a regular Moodle config.php")
                update(cfg, config)
                if "MOO_ACCESS" in os.environ:
                    if __package__:
                        from .restore_access import apply_access
                    else:
                        from restore_access import apply_access
                    apply_access(cfg, *os.environ["MOO_ACCESS"].split())
        if not dry:
            if state:
                state.save(trees)
            mounted = mounts()
            for t in trees:
                # Recheck just before publication, including newly populated targets.
                if (t.target.resolve() != t.target or t.target.is_symlink()
                        or identity(t.target) != t.identity or any(t.target in m.parents for m in mounted)
                        or (t.method == "rename" and t.target in mounted)
                        or (not t.populated and t.target.exists() and populated_target(t.target, t.key))):
                    raise ValueError("Target changed during staging: " + str(t.target))
            publish(trees, keep)
            if state:
                state.write_manifest(trees, "saved")


def main():
    folder, keep, dry, gui, approval, create, *args = sys.argv[1:]
    folder = Path(folder).resolve()
    keep = keep == "true"
    paths = dict(zip(args[::2], args[1::2]))
    select(local_inventory(folder), components=",".join(paths))
    stamp = datetime.now().strftime("%Y%m%d-%H%M%S")
    trees = plan(folder, {k: v for k, v in paths.items() if k not in ("database", "extrabase")}, keep, stamp, protected_paths(folder))
    config = sys.stdin.buffer.read().decode("utf-8").split("\0")
    if len(config) != 10:
        raise ValueError("Invalid restore settings. Update server scripts via Deploy scripts.")
    if "moodlecode" in paths and "database" not in paths and not config[5]:
        current = Path(paths["moodlecode"]) / "config.php"
        if current.is_file() and not current.is_symlink():
            match = literals(current.read_text(encoding="utf-8")).get("wwwroot")
            if not match:
                raise ValueError("Cannot preserve non-literal wwwroot during code-only restore")
            config[5] = decode(match["value"])
    state = PreviousState(folder, stamp, paths, config, create == "true") if keep else None
    if state and any(overlap(state.directory, t.target) for t in trees):
        raise ValueError("Previous state directory overlaps a restore target")
    for t in trees:
        print(f"{t.key}: {t.target} ({t.method})", flush=True)
    if any(t.method == "rsync" for t in trees):
        if not shutil.which("rsync") or subprocess.run(
                ["rsync", "--version"], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL).returncode:
            return 8
    populated = [str(t.target) for t in trees if t.populated]
    if populated and dry != "true":
        targets = [(str(t.target), t.identity, t.method, t.populated) for t in trees]
        token = hashlib.sha256(json.dumps([str(folder), targets, keep]).encode()).hexdigest()
        if approval not in ("yes", token):
            if gui == "true":
                print("@OVERWRITE|" + token + "|" + json.dumps(populated))
                return 9
            print("Non-empty targets will be replaced:", *populated, sep="\n", flush=True)
            try:
                print("Replace their contents? [y/N] ", end="", flush=True)
                with open("/dev/tty", "r") as tty:
                    if tty.readline().strip().lower() not in ("y", "yes"):
                        return 9
            except OSError:
                sys.exit("No terminal. Specify --overwrite to confirm replacement.")
    for key in ("database", "extrabase"):
        if key in paths:
            print("Checking", key + ".sql.gz", flush=True)
            subprocess.run(["gzip", "-t", "--", str(folder / (key + ".sql.gz"))], check=True)
    restore(folder, trees, keep, dry == "true", config[:6], state,
            replace_url=bool(config[5] and "database" in paths))
    return 0


if __name__ == "__main__":
    try:
        sys.exit(main())
    except (OSError, EOFError, ValueError, tarfile.TarError, subprocess.CalledProcessError) as error:
        print("File restore failed:", error, file=sys.stderr)
        sys.exit(5)

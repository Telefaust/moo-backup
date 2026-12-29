"""Read literal Moodle and Extra settings without executing archived code."""

import json
import os
import re
import shlex
import sys
import tarfile
from pathlib import Path


if __package__:
    from .restore_components import local_inventory, AVAILABLE
else:
    from restore_components import local_inventory, AVAILABLE


LIB = Path(__file__).resolve().parent / "lib"
if not (LIB / "db_options.py").is_file():
    LIB = LIB.parent.parent / "remote" / "lib"
sys.path.insert(0, str(LIB))
from db_options import FIELDS, STRING, decode, defaults, endpoint, literals, php_string, validate


def env_values(path):
    values = {}
    if not path.is_file():
        return values
    for line in path.read_text(encoding="utf-8").splitlines():
        if not line.strip().startswith(("BACKUPER_EXTRA_", "BACKUPER_LOCATION=", "MOODLE_ROOT=")):
            continue
        parts = shlex.split(line, comments=True)
        if len(parts) != 1 or "=" not in parts[0]:
            raise ValueError("Invalid Extra setting")
        key, value = parts[0].split("=", 1)
        values[key] = value
    return values


def archived_config(archive):
    with open(archive, "rb") as stream, tarfile.open(fileobj=stream, mode="r|gz") as tar:
        for member in tar:
            if member.isfile() and re.fullmatch(r"(?:\./)?[^/]+/config\.php", member.name):
                return tar.extractfile(member).read().decode("utf-8")
    raise ValueError("Missing archived config.php")


def resolve(folder, config, env, moodle, extra, args, code=None, overrides=None):
    if code is None:
        code = moodle
    manifest = json.loads((folder / "manifest.json").read_text(encoding="utf-8"))
    other = manifest.get("extra") or {}
    main, app = args[:4], args[4:]
    archive = folder / "moodlecode.tar.gz"
    archived = None
    if code:
        # Reject unsupported assignments before replacing any target files.
        archived = archived_config(archive)
        matches = literals(archived)
        if not all(matches.get(k) for k in FIELDS + ("dataroot",)):
            raise ValueError("Unsupported archived config.php")

    settings = env_values(env)
    if extra and not all(app):
        app[1] = app[1] or settings.get("BACKUPER_EXTRA_DB") or other.get("database", "")
        host = settings.get("BACKUPER_EXTRA_DB_HOST", "")
        user = settings.get("BACKUPER_EXTRA_DB_USER", "")
        if not settings.get("BACKUPER_EXTRA_DB"):
            if other.get("db_host") != manifest.get("dbhost"):
                host = host or other.get("db_host", "")
            if other.get("db_user") != manifest.get("dbuser"):
                user = user or other.get("db_user", "")
        app[0] = app[0] or host
        app[2] = app[2] or user
        if host and user and app[0] == host and app[2] == user:
            app[3] = app[3] or settings.get("BACKUPER_EXTRA_DB_PASS", "")

    content = ""
    live_config = True
    need_credentials = ((moodle or code) and not all(main)) or (extra and not all(app))
    if overrides is not None or need_credentials:
        try:
            content = config.read_text(encoding="utf-8")
        except FileNotFoundError:
            live_config = False
            content = archived or ""
            if archived is None and local_inventory(folder).get("moodlecode") == AVAILABLE:
                try:
                    content = archived_config(archive)
                except (OSError, EOFError, ValueError, tarfile.TarError):
                    # An unselected code archive is only an optional credential source.
                    content = ""
    if need_credentials:
        matches = literals(content)
        current = {}
        for i, key in enumerate(FIELDS):
            if matches.get(key) and (not main[i] or (i in (0, 2) and not main[3])):
                current[key] = decode(matches[key]["value"])
        for i, key in enumerate(FIELDS[:3]):
            main[i] = main[i] or current.get(key) or manifest.get(key, "")
        if main[0] == current.get("dbhost") and main[2] == current.get("dbuser"):
            main[3] = main[3] or current.get("dbpass", "")
    if extra:
        host = settings.get("BACKUPER_EXTRA_DB_HOST") or main[0]
        user = settings.get("BACKUPER_EXTRA_DB_USER") or main[2]
        app[0] = app[0] or host
        app[2] = app[2] or user
        if app[0] == host and app[2] == user:
            app[3] = app[3] or settings.get("BACKUPER_EXTRA_DB_PASS", "")
        if app[0] == main[0] and app[2] == main[2]:
            app[3] = app[3] or main[3]
    if extra or moodle or code:
        def same(left, right):
            def host(value):
                value = value.lower().rstrip(".")
                return "localhost" if value in ("127.0.0.1", "::1", "[::1]") else value
            return (left[1] and left[1] == right[1] and
                    (not left[0] or not right[0] or host(left[0]) == host(right[0])))

        sites = [main, [manifest.get("dbhost", ""), manifest.get("dbname")]]
        if extra:
            try:
                live = literals(config.read_text(encoding="utf-8"))
            except (FileNotFoundError, PermissionError):
                live = {}
            if live.get("dbname"):
                sites.append([decode(live["dbhost"]["value"]) if live.get("dbhost") else "",
                              decode(live["dbname"]["value"])])
        extras = [app, [other.get("db_host") or manifest.get("dbhost", ""), other.get("database")],
                  [settings.get("BACKUPER_EXTRA_DB_HOST") or main[0], settings.get("BACKUPER_EXTRA_DB")]]
        if ((extra and any(same(app, site) for site in sites)) or
                ((moodle or code) and any(same(main, target) for target in extras))):
            raise ValueError("Moodle and Extra databases coincide")
    values = main + app
    if overrides is not None:
        values.extend(transport(content, live_config, archived, values, moodle, *overrides))
    return values


def transport(content, live, archived, values, moodle, port="", socket=""):
    """Use the target transport even with a password supplied via GUI."""
    host = values[0]
    selected = validate(port, socket)
    code = archived is not None
    match = literals(content).get("dbhost")
    source = decode(match["value"]) if match else ""
    if not host and values[4]:
        host = source
        values[0] = host
    if not (moodle or code) and values[4] != host:
        return "", ""
    if content and not source and not any(selected):
        raise ValueError("Unknown Moodle DB host")
    if content and host == source:
        original = endpoint(content)
        if not any(selected):
            if original[1] and not live:
                raise ValueError("Confirm archived socket with --db-socket")
            selected = original
        if live and moodle and not code and original != selected:
            raise ValueError("Database transport differs from installed Moodle")
    if code:
        endpoint(archived, selected)
    if host and (moodle or code or host == values[4]):
        defaults(host, values[2] or "check", "", *selected)
    return selected


def target_transport(host):
    if host and host == os.environ.get("MOO_DB_HOST"):
        return os.environ["MOO_DB_PORT"], os.environ["MOO_DB_SOCKET"]
    return "", ""


def update(config, args):
    content = config.read_text(encoding="utf-8")
    matches = literals(content)
    changes = []
    for key, value in zip(FIELDS + ("dataroot", "wwwroot"), args):
        if not value:
            continue
        if not matches.get(key):
            raise ValueError("Missing or ambiguous literal setting: " + key)
        start, end = matches[key].span("value")
        quoted = php_string(value)
        changes.append((start, end, quoted))
    for start, end, quoted in sorted(changes, reverse=True):
        content = content[:start] + quoted + content[end:]
    if "MOO_DB_HOST" in os.environ:
        content = endpoint(content, target_transport(args[0]))
    config.write_text(content, encoding="utf-8")


def check_site(config, data, host="", name=""):
    """Never start CLI maintenance against a different site after a partial import."""
    content = config.read_text(encoding="utf-8")
    values = literals(content)
    if name and "MOO_DB_HOST" in os.environ and endpoint(content) != target_transport(host):
        raise ValueError("Unexpected Moodle database transport")

    def read(key):
        if not values.get(key):
            raise ValueError("Missing or dynamic " + key)
        return decode(values[key]["value"])

    target = Path(read("dataroot"))
    if not target.is_absolute() or not target.is_dir() or not target.samefile(data):
        raise ValueError("Unexpected Moodle dataroot")
    if name and (read("dbhost") != host or read("dbname") != name):
        raise ValueError("Unexpected Moodle database")


def run():
    if sys.argv[1] == "check-site":
        check_site(Path(sys.argv[2]), *sys.argv[3:])
        return
    if sys.argv[1] == "site":
        # Never execute config.php to locate the destination site's lock.
        webroot, requested, fallback, backup = sys.argv[2:]
        current = ""
        if webroot and not requested:
            config = Path(webroot) / "config.php"
            if config.is_file():
                match = literals(config.read_text(encoding="utf-8")).get("dataroot")
                if not match:
                    raise ValueError("Specify --dataroot for a dynamic site configuration")
                current = decode(match["value"])
        target = requested or current or fallback
        path = Path(target)
        if (not path.is_absolute() or path.is_symlink() or ".." in path.parts
                or path.resolve().parent == path.resolve() or any(c in target for c in "\r\n\0")):
            raise ValueError("Invalid site dataroot")
        root = path.resolve()
        folder = Path(backup).resolve()
        if root == folder or root in folder.parents or folder in root.parents:
            raise ValueError("Dataroot overlaps backup")
        print(root)
        return
    args = sys.stdin.buffer.read().decode("utf-8").split("\0")
    if sys.argv[1] == "update":
        update(Path(sys.argv[2]), args)
        return
    values = resolve(Path(sys.argv[2]), Path(sys.argv[3]), Path(sys.argv[4]),
                     sys.argv[5] == "true", sys.argv[6] == "true", args, code=sys.argv[7] == "true",
                     overrides=sys.argv[8:])
    if len(values) != 10 or any(re.search(r"[\r\n\x00]", v) for v in values):
        raise ValueError("Invalid database settings")
    sys.stdout.buffer.write(("\0".join(values) + "\0").encode("utf-8"))


if __name__ == "__main__":
    try:
        run()
    except Exception:
        sys.exit("Cannot read or update restore settings. Check paths, permissions and literal values.")

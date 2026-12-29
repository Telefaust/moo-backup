"""Save the selected target databases before publishing any restored files."""

import gzip
import json
import os
import re
import shutil
import subprocess
import tempfile
from contextlib import contextmanager
from pathlib import Path


if __package__:
    from .restore_config import defaults, target_transport
else:
    from restore_config import defaults, target_transport


@contextmanager
def client_args(credentials):
    host, name, user, password = credentials
    if not name or name.startswith("-") or not host or not user:
        raise ValueError("Invalid database connection settings")
    content = defaults(host, user, password, *target_transport(host))
    with tempfile.NamedTemporaryFile(mode="w", encoding="utf-8") as options:
        options.write(content)
        options.flush()
        yield ["--defaults-file=" + options.name, "--host=" + host, "--user=" + user]


def estimate(credentials, create):
    """Only ER_BAD_DB_ERROR means the target database is absent."""
    client = shutil.which("mariadb") or "mysql"
    query = ("SELECT COALESCE(SUM(data_length + index_length),0) "
             "FROM information_schema.tables WHERE table_schema=DATABASE()")
    with client_args(credentials) as options:
        result = subprocess.run([client, *options, "--database=" + credentials[1], "-BN", "-e", query],
                                capture_output=True)
    if result.returncode:
        if create and re.search(rb"(?m)^ERROR 1049 \(42000\)", result.stderr):
            return None
        raise ValueError("Cannot inspect target database " + credentials[1])
    size = result.stdout.strip()
    if not size.isdigit():
        raise ValueError("Cannot estimate target database " + credentials[1])
    return max(1024 * 1024, int(size) * 110 // 100)


def dump_tools():
    binary = shutil.which("mariadb-dump") or shutil.which("mysqldump")
    if not binary:
        raise ValueError("Install mariadb-dump or mysqldump before saving the previous state")
    base = Path(__file__).resolve().parent
    library = base / "lib" / "progress.sh"
    if not library.is_file() and base.name == "restore":
        library = base.parent / "remote" / "lib" / "progress.sh"
    if not library.is_file():
        raise ValueError("Missing lib/progress.sh. Update server scripts via Deploy scripts.")
    return binary, library


def verify_dump(path):
    with gzip.open(path, "rb") as stream:
        if not stream.read(1):
            raise ValueError("Empty database dump: " + path.name)
        while stream.read(1024 * 1024):
            pass


def dump_database(credentials, path):
    binary, library = dump_tools()
    pipeline = 'source "$1"; shift; dump_sql "$@" | gzip -c'
    with client_args(credentials) as options, path.open("xb") as output:
        subprocess.run(["bash", "-eo", "pipefail", "-c", pipeline, "pre-restore", str(library),
                        binary, options[0], credentials[1], *options[1:]], stdout=output, check=True)
    verify_dump(path)


class PreviousState:
    def __init__(self, folder, stamp, paths, values, create):
        self.folder = folder
        self.directory = folder.parent / ("pre-restore-" + stamp)
        self.stamp = stamp
        self.create = create
        self.credentials = {}
        self.databases = {}
        if "database" in paths:
            self.credentials["database"] = values[:4]
        if "extrabase" in paths:
            self.credentials["extrabase"] = values[6:10]

    def estimate_bytes(self):
        if os.path.lexists(self.directory) or not os.access(self.directory.parent, os.W_OK | os.X_OK):
            raise ValueError("Cannot create previous state at " + str(self.directory))
        total = 65536
        for key, credentials in self.credentials.items():
            host, name, user, _ = credentials
            size = estimate(credentials, self.create)
            self.databases[key] = dict(host=host, name=name, user=user, existed=size is not None,
                                       dump=key + ".sql.gz" if size is not None else None)
            if size is not None:
                dump_tools()
                total += size
            else:
                print("Database did not exist:", name, flush=True)
        return total

    def save(self, trees):
        self.directory.mkdir(mode=0o700)
        print("Saving previous state in", self.directory, flush=True)
        for key, db in self.databases.items():
            if not db["existed"]:
                if estimate(self.credentials[key], self.create) is not None:
                    raise ValueError("Database appeared during staging. Retry restore.")
                continue
            print("Saving and verifying", db["dump"], flush=True)
            dump_database(self.credentials[key], self.directory / db["dump"])
        self.write_manifest(trees, "prepared")
        print("@PREVIOUS_STATE|" + str(self.directory), flush=True)

    def write_manifest(self, trees, status):
        files = {t.key: dict(target=str(t.target), existed=t.identity is not None,
                             previous=str(t.previous) if t.previous else None, method=t.method)
                 for t in trees}
        data = dict(format="pre-restore", timestamp=self.stamp, source=str(self.folder),
                    status=status, databases=self.databases, files=files)
        pending = self.directory / "manifest.json.tmp"
        with pending.open("x", encoding="utf-8") as stream:
            json.dump(data, stream, indent=2, ensure_ascii=False)
            stream.write("\n")
            stream.flush()
            os.fsync(stream.fileno())
        pending.replace(self.directory / "manifest.json")

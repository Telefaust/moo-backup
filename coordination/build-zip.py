#!/usr/bin/env python3
"""Собирает проверяемую поставку координации из локального рабочего дерева."""

from __future__ import annotations

import hashlib
import io
import json
import re
import stat
import subprocess
import sys
import unicodedata
import zipfile
from pathlib import Path, PurePosixPath

HERE = Path(__file__).resolve().parent
ROOT = HERE.parent
PLUGIN_ROOT = ROOT / "moodle-plugin"
MODULES = ("site_lock.sh", "site_fs.py", "quiz_backup.php")
DEPENDENCIES = (
    "Linux",
    "Bash >= 4.1",
    "Python >= 3.8",
    "util-linux (findmnt, flock)",
    "PHP CLI with flock and exec, available as php in PATH",
    "python3 available in PHP PATH",
    "renameat2 RENAME_NOREPLACE in libc, kernel and target filesystem",
)


def read_file(path: Path) -> bytes:
    if not stat.S_ISREG(path.lstat().st_mode):
        raise ValueError(f"Ожидался обычный файл: {path}")
    return path.read_bytes()


def read_tree(root: Path, files: dict[str, bytes], prefix: str = "") -> None:
    if not stat.S_ISDIR(root.lstat().st_mode):
        raise ValueError(f"Ожидался обычный каталог: {root}")
    for path in sorted(root.iterdir()):
        name = f"{prefix}{path.name}"
        if stat.S_ISDIR(path.lstat().st_mode):
            read_tree(path, files, f"{name}/")
        else:
            files[name] = read_file(path)


def validate_names(files: dict[str, bytes]) -> None:
    entries = {}
    for name in files:
        parts = name.split("/")
        if any(part in ("", ".", "..") or part.endswith((".", " ")) for part in parts):
            raise ValueError(f"Недопустимый путь ZIP: {name!r}")
        if re.search(r'[\\:*?"<>|\x00-\x1f]', name):
            raise ValueError(f"Недопустимый путь ZIP: {name!r}")
        for end in range(1, len(parts) + 1):
            path = "/".join(parts[:end])
            entry = (path, end == len(parts))
            key = unicodedata.normalize("NFC", path).casefold()
            if entries.setdefault(key, entry) != entry:
                raise ValueError(f"Коллизия пути ZIP: {name!r}")


def sha256(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def hashes(files: dict[str, bytes]) -> dict[str, str]:
    return {name: sha256(data) for name, data in sorted(files.items())}


def checksum_file(files: dict[str, bytes]) -> bytes:
    return "".join(f"{digest}  {name}\n" for name, digest in hashes(files).items()).encode("utf-8")


def json_file(data: dict) -> bytes:
    return (json.dumps(data, ensure_ascii=False, indent=2) + "\n").encode("utf-8")


def build_zip(files: dict[str, bytes]) -> bytes:
    validate_names(files)
    buffer = io.BytesIO()
    with zipfile.ZipFile(buffer, "w") as archive:
        for name, data in sorted(files.items()):
            entry = zipfile.ZipInfo(name)
            entry.create_system = 3
            mode = 0o755 if PurePosixPath(name).suffix in (".sh", ".py") else 0o644
            entry.external_attr = (stat.S_IFREG | mode) << 16
            archive.writestr(entry, data, compress_type=zipfile.ZIP_DEFLATED, compresslevel=9)
    return buffer.getvalue()


def build_plugin(component: str, kind: str) -> tuple[int, dict[str, str], bytes]:
    files = {}
    read_tree(PLUGIN_ROOT / kind / "backupnotice", files)
    # Older Windows checkouts predate the project's LF attributes.
    for path in files:
        if PurePosixPath(path).suffix in (".php", ".css", ".md", ".txt"):
            files[path] = files[path].replace(b"\r\n", b"\n")
    version_php = files["version.php"].decode("utf-8")
    match = re.search(r"^\$plugin->version\s*=\s*([1-9]\d*)\s*;", version_php, re.MULTILINE)
    component_line = rf"^\$plugin->component\s*=\s*'{re.escape(component)}'\s*;"
    if not match or not re.search(component_line, version_php, re.MULTILINE):
        raise ValueError(f"Неверные идентификатор или версия в version.php плагина {component}")
    if "LICENSE.txt" not in files:
        files["LICENSE.txt"] = read_file(PLUGIN_ROOT / "LICENSE.txt")
    archive = build_zip({f"backupnotice/{name}": data for name, data in files.items()})
    return int(match[1]), hashes(files), archive


def library_files() -> dict[str, bytes]:
    files = {
        "VERSION": read_file(HERE / "VERSION").replace(b"\r\n", b"\n"),
        "CHANGELOG.md": read_file(HERE / "CHANGELOG.md"),
        "LICENSE": read_file(ROOT / "LICENSE"),
        "LICENSE-GPL.txt": read_file(PLUGIN_ROOT / "LICENSE.txt"),
        "docs/site-lock.md": read_file(ROOT / "docs" / "site-lock.md"),
        "docs/compatibility.md": read_file(HERE / "compatibility.md"),
        "docs/API.md": read_file(HERE / "API.md"),
        "docs/LOCK-EVENTS.md": read_file(HERE / "LOCK-EVENTS.md"),
        "tests/coordination-smoke.sh": read_file(ROOT / "tests" / "coordination-smoke.sh"),
        "tests/test_coordination.py": read_file(ROOT / "tests" / "test_coordination.py"),
        "tests/test_quiz_api.py": read_file(ROOT / "tests" / "test_quiz_api.py"),
    }
    for name in MODULES:
        source = read_file(ROOT / "remote" / "lib" / name)
        if b"\r" in source:
            raise ValueError(f"Общий модуль должен содержать только LF: {name}")
        files[f"lib/{name}"] = source
    read_tree(HERE / "fixtures", files, "tests/fixtures/")
    return files


def source_commit() -> str:
    return subprocess.check_output(
        ["git", "rev-parse", "--verify", "HEAD"], cwd=ROOT, text=True
    ).strip()


def protocol_version(files: dict[str, bytes], version: str, plugin_versions: dict[str, int]) -> int:
    source = files["lib/quiz_backup.php"].decode("utf-8")
    library = re.search(r"^const QUIZ_BACKUP_LIBRARY_VERSION\s*=\s*'([^']+)';", source, re.MULTILINE)
    protocol = re.search(r"^const QUIZ_BACKUP_PROTOCOL\s*=\s*([1-9]\d*);", source, re.MULTILINE)
    plugins = re.search(r"^const QUIZ_BACKUP_PLUGIN_VERSIONS\s*=\s*\[([^\]]*)\];", source, re.MULTILINE)
    if not library or library[1] != version or not protocol or not plugins:
        raise ValueError("VERSION и константы идентификации в quiz_backup.php не согласованы")
    pair = dict(re.findall(r"'([a-z_]+)'\s*=>\s*([1-9]\d*)\s*(?:,|$)", plugins[1].strip()))
    if {name: int(number) for name, number in pair.items()} != plugin_versions:
        raise ValueError("Версии архивов плагинов не согласованы с quiz_backup.php")
    return int(protocol[1])


def write_delivery(output: Path, artifacts: dict[str, bytes]) -> None:
    for directory in (output.parent, output):
        directory.mkdir(exist_ok=True)
        if not stat.S_ISDIR(directory.lstat().st_mode):
            raise ValueError(f"Ожидался обычный каталог: {directory}")

    missing = {}
    for name, data in artifacts.items():
        path = output / name
        try:
            previous = read_file(path)
        except FileNotFoundError:
            missing[path] = data
        else:
            if previous != data:
                raise ValueError(f"Изменилась поставка {path}. Назначьте новую версию.")
    for path, data in missing.items():
        with path.open("xb") as target:
            target.write(data)


def main() -> None:
    files = library_files()
    version = files["VERSION"].decode("ascii").strip()
    if not re.fullmatch(r"(?:0|[1-9]\d*)\.(?:0|[1-9]\d*)\.(?:0|[1-9]\d*)(?:-rc\.[1-9]\d*)?", version):
        raise ValueError(f"Требуется версия SemVer в формате X.Y.Z или X.Y.Z-rc.N: {version!r}")

    archives = {}
    plugin_versions = {}
    plugin_files = {}
    for kind in ("local", "quizaccess"):
        component = f"{kind}_backupnotice"
        plugin_versions[component], plugin_files[component], archives[f"{component}.zip"] = (
            build_plugin(component, kind)
        )
    manifest = {
        "example_only": False,
        "protocol": protocol_version(files, version, plugin_versions),
        "library_version": version,
        "source_commit": source_commit(),
        "allowed_plugin_pairs": [plugin_versions],
        "dependencies": DEPENDENCIES,
        "files": hashes(files),
    }
    files["MANIFEST.json"] = json_file(manifest)
    files["SHA256SUMS"] = checksum_file(files)
    archives[f"moodle-site-coordination-{version}.zip"] = build_zip(files)

    artifacts = dict(archives)
    artifacts["DELIVERY.json"] = json_file({
        "example_only": False,
        "archives": hashes(archives),
        "plugin_versions": plugin_versions,
        "plugin_files": plugin_files,
    })
    artifacts["SHA256SUMS"] = checksum_file(artifacts)
    output = ROOT / "dist" / f"coordination-{version}"
    write_delivery(output, artifacts)
    print(output)

    outer = {f"delivery/{name}": data for name, data in artifacts.items()}
    outer["TOOLBOARD.md"] = read_file(HERE / "TOOLBOARD.md")
    outer["SHA256SUMS"] = checksum_file(outer)
    name = f"toolboard-coordination-{version}.zip"
    package = {name: build_zip(outer)}
    package[name + ".sha256"] = checksum_file(package)
    write_delivery(output.parent, package)
    print(output.parent / name)


if __name__ == "__main__":
    try:
        main()
    except (OSError, ValueError, KeyError, subprocess.CalledProcessError) as error:
        sys.exit(f"Ошибка сборки: {error}")

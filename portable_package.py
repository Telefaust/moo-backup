"""Assemble only approved portable files and verify the ZIP before publication."""
import hashlib
import os
from pathlib import Path
import re
import shutil
import stat
import sys
import tempfile
from zipfile import ZipFile, ZIP_DEFLATED

ROOT = Path(__file__).resolve().parent
DIST = ROOT / "dist" / "Moo-backup"
FILES = set("""
README.md VERSION CHANGELOG.md LICENSE THIRD_PARTY_LICENSES.txt
docs/site-lock.md gui/profiles.json.example moodle-plugin/README.md moodle-plugin/LICENSE.txt
remote/lib/archive.sh
remote/lib/backup_notice.sh
remote/lib/backup_supervisor.py
remote/lib/common.sh
remote/lib/config.sh
remote/lib/database.sh
remote/lib/db_options.py
remote/lib/extra.sh
remote/lib/logging.sh
remote/lib/maintenance.sh
remote/lib/parse_config.php
remote/lib/permissions.sh
remote/lib/plugins.sh
remote/lib/progress.sh
remote/lib/quiz.sh
remote/lib/quiz_backup.php
remote/lib/run_quiz_php.sh
remote/lib/site_fs.py
remote/lib/site_lock.sh
remote/moodle-backup.env.example
remote/moodle-backup.sh
remote/setup-moodledata-acl.sh
restore/RESTORE.md
restore/moodle-restore.sh
restore/restore_access.py
restore/restore_components.py
restore/restore_config.py
restore/restore_files.py
restore/restore_state.py
restore/restore_urls.php
""".split())
# LF-normalized hashes of reviewed templates. Never publish an edited local sample.
SAMPLES = {
    "remote/moodle-backup.env.example": "28970a9295d779af62cc0614f4ec8dc3476903c210fde299d5c058319bf01c75",
    "gui/profiles.json.example": "ff8df4846dbc07b1c9feac35fd522725cdf79acad9b56ad6e1289075973f0bbd",
}
PLUGINS = {
    "local": set("""
        README.md
        classes/notice.php
        classes/privacy/provider.php
        db/access.php
        index.php
        lang/en/local_backupnotice.php
        lang/ru/local_backupnotice.php
        lib.php
        settings.php
        status.php
        styles.css
        version.php
        LICENSE.txt
    """.split()),
    "quizaccess": set("""
        classes/privacy/provider.php
        lang/en/quizaccess_backupnotice.php
        lang/ru/quizaccess_backupnotice.php
        rule.php
        version.php
        LICENSE.txt
    """.split()),
}
PRIVATE = re.compile(
    r"(^|/)(keys/|__pycache__/|profiles\.json$|id_(rsa|dsa|ecdsa|ed25519)(\.|$)|"
    r".*\.(env|pem|key|ppk|p12|pfx|pyc|pyo|log|bak|tmp)$)", re.I)


def regular(path):
    info = path.lstat()
    if getattr(info, "st_file_attributes", 0) & stat.FILE_ATTRIBUTE_REPARSE_POINT or stat.S_ISLNK(info.st_mode):
        raise ValueError(f"Link in package: {path}")
    if not stat.S_ISREG(info.st_mode) and not stat.S_ISDIR(info.st_mode):
        raise ValueError(f"Unsupported file: {path}")
    return stat.S_ISREG(info.st_mode)


def inventory(root):
    regular(root)
    result = set()
    for path in root.rglob("*"):
        if regular(path):
            name = path.relative_to(root).as_posix()
            if PRIVATE.search(name):
                raise ValueError(f"Private or temporary file: {path}")
            result.add(name)
    return result


def check_files(actual, expected):
    if actual != expected:
        raise ValueError(f"Unexpected or missing package files: {sorted(actual ^ expected)}")


def preflight():
    if os.path.lexists(DIST):
        inventory(DIST)  # --noconfirm replaces this directory, protect existing profiles.
    for name in FILES:
        path = ROOT / name
        for parent in path.relative_to(ROOT).parents:
            regular(ROOT / parent)
        if not regular(path):
            raise ValueError(f"Missing package file: {name}")
        if name in SAMPLES:
            digest = hashlib.sha256(path.read_bytes().replace(b"\r\n", b"\n")).hexdigest()
            if digest != SAMPLES[name]:
                raise ValueError(f"Unreviewed local template: {name}")
    for kind, allowed in PLUGINS.items():
        folder = ROOT / "moodle-plugin" / kind / "backupnotice"
        check_files(inventory(folder), allowed - {"LICENSE.txt"})


def verify(archive, expected):
    with ZipFile(archive) as z:
        names = z.namelist()
        if len(set(names)) != len(names) or z.testzip() is not None:
            raise ValueError("Duplicate or corrupt ZIP entry")
        check_files(set(names), {"Moo-backup/" + n for n in expected} | {"Moo-backup/gui/keys/"})


def package(archive):
    preflight()
    runtime = inventory(DIST / "_internal")
    required = {"base_library.zip", "_tkinter.pyd", "_tcl_data/init.tcl", "_tk_data/tk.tcl"}
    if not required <= runtime:
        raise ValueError(f"Missing Python/Tk runtime: {sorted(required - runtime)}")
    expected = {"Moo-backup.exe", "PORTABLE.txt"} | {"_internal/" + n for n in runtime}
    check_files(inventory(DIST), expected)
    for name in FILES:
        dest = DIST / name
        dest.parent.mkdir(parents=True, exist_ok=True)
        shutil.copyfile(ROOT / name, dest)
    expected.update(FILES)
    (DIST / "gui/keys").mkdir()
    (DIST / "moodle-plugin/dist").mkdir()
    for kind, allowed in PLUGINS.items():
        source = ROOT / "moodle-plugin" / kind / "backupnotice/version.php"
        version = re.search(r"\$plugin->version\s*=\s*(\d+)", source.read_text("utf8"))[1]
        name = f"moodle-plugin/dist/{kind}_backupnotice_moodle40-{version}.zip"
        regular(ROOT / name)
        shutil.copyfile(ROOT / name, DIST / name)
        with ZipFile(DIST / name) as plugin:
            check_files(set(plugin.namelist()), {"backupnotice/" + n for n in allowed})
            if len(plugin.namelist()) != len(allowed) or plugin.testzip() is not None:
                raise ValueError(f"Invalid plugin ZIP: {name}")
        expected.add(name)
    check_files(inventory(DIST), expected)
    with tempfile.TemporaryDirectory(dir=archive.parent) as work:
        candidate = Path(work) / archive.name
        with ZipFile(candidate, "w", ZIP_DEFLATED) as z:
            for name in sorted(expected):
                z.write(DIST / name, "Moo-backup/" + name)
            z.writestr("Moo-backup/gui/keys/", b"")
        verify(candidate, expected)
        os.replace(candidate, archive)


if __name__ == "__main__":
    if sys.argv[1:] == ["--check"]:
        preflight()
    else:
        package(Path(sys.argv[1]))

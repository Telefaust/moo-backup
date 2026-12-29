"""Shared GUI and server inventory of the six restorable components."""

import json
import sys
from pathlib import Path


FILES = {
    "database": "database.sql.gz",
    "moodlecode": "moodlecode.tar.gz",
    "moodledata": "moodledata.tar.gz",
    "extrabase": "extrabase.sql.gz",
    "extracode": "extracode.tar.gz",
    "extradata": "extradata.tar.gz",
}
LABELS = {
    "database": "Moodle database", "moodlecode": "Moodle code", "moodledata": "Moodledata",
    "extrabase": "Extra database", "extracode": "Extra code", "extradata": "Extra data",
}
DATABASES = {"database", "extrabase"}
AVAILABLE = "Available"


def names(value):
    if not isinstance(value, list) or not all(isinstance(s, str) and s for s in value):
        raise ValueError("Invalid manifest.json component list")
    return set(value)


def inventory(raw, present):
    manifest = json.loads(raw)
    if not isinstance(manifest, dict) or not isinstance(manifest.get("extra", {}), dict):
        raise ValueError("Invalid manifest.json")
    declared = names(manifest.get("components"))
    if not declared.intersection(FILES.values()):
        raise ValueError("No restorable components declared in manifest.json")
    extra = manifest.get("extra", {})
    secondary = names(extra["files"]) if "files" in extra else None
    result = {}
    for key, filename in FILES.items():
        if key.startswith("extra") and secondary is not None and (
                (filename in declared) != (filename in secondary)):
            result[key] = "Manifest conflict"
        elif filename in declared:
            result[key] = AVAILABLE if filename in present else "File missing"
        elif filename in present:
            result[key] = "Not in manifest"
    return result


def local_inventory(folder):
    manifest = folder / "manifest.json"
    if manifest.is_symlink() or not manifest.is_file():
        raise ValueError("Missing or invalid manifest.json")
    present = {name for name in FILES.values()
               if not (folder / name).is_symlink() and (folder / name).is_file()}
    return inventory(manifest.read_bytes(), present)


def select(items, only="all", skip_db=False, components=None):
    if components is None:
        selected = [k for k in items if items[k] != "Not in manifest" and
                    (only == "all" or k.startswith("extra") == (only == "extra"))]
    else:
        selected = components.split(",")
        if not selected or len(selected) != len(set(selected)) or any(k not in FILES for k in selected):
            raise ValueError("Invalid --components list: " + components)
    selected = [k for k in selected if not (skip_db and k in DATABASES)]
    if not selected:
        raise ValueError("No components selected for restore")
    errors = [FILES[k] + ": " + items.get(k, "Not in manifest")
              for k in selected if items.get(k) != AVAILABLE]
    if errors:
        raise ValueError(", ".join(errors))
    return selected


if __name__ == "__main__":
    try:
        folder, only, skip, *explicit = sys.argv[1:]
        print(",".join(select(local_inventory(Path(folder)), only, skip == "true", *explicit)))
    except (OSError, ValueError) as error:
        sys.exit("Cannot select backup components: " + str(error))

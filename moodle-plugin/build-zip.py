#!/usr/bin/env python3
"""Build the same install ZIPs as the coordination delivery."""
import runpy
from pathlib import Path

ROOT = Path(__file__).resolve().parent
DIST = ROOT / "dist"


def main():
    build = runpy.run_path(str(ROOT.parent / "coordination" / "build-zip.py"))["build_plugin"]
    DIST.mkdir(exist_ok=True)
    for kind in ("local", "quizaccess"):
        component = kind + "_backupnotice"
        version, _, data = build(component, kind)
        path = DIST / f"{component}_moodle40-{version}.zip"
        path.write_bytes(data)
        print(f"Created: {path}")


if __name__ == "__main__":
    main()

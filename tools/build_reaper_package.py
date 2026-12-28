#!/usr/bin/env python3
"""Build STEMwerk.ReaperPkg: one file that is dragged onto REAPER 7.86 or newer.

It holds the scripts only, from the same list as ReaPack (index.xml). Python, FFmpeg and the
models are arranged by Setup. Format: https://www.cockos.com/reaper/sdk/reaper-package-info.txt
"""
import argparse
import re
import subprocess
import xml.etree.ElementTree as ET
import zipfile
from pathlib import Path, PurePosixPath
from urllib.parse import unquote, urlsplit

ROOT = Path(__file__).resolve().parents[1]
# The folder that every installer uses, so that Command IDs and toolbars stay the same.
FOLDER = "Scripts/STEMwerk-reaper/"
INFO = """STEMwerk {version}

NEXT STEP
Open the Action List (press ?), search for "STEMwerk_Setup_Toolbar" and run it.
It adds the STEMwerk toolbar.

Windows: STEMwerk also needs its Setup, which installs Python and the models:
https://github.com/flarkflarkflark/STEMwerk-reaper/releases
macOS and Linux: run "STEMwerk-SETUP" from the Action List; it installs what is needed.

Questions: https://forum.cockos.com/showthread.php?t=308112
"""


def payload():
    """(source file, path inside the STEMwerk folder, only for macOS) for each file of the index."""
    version = ET.parse(ROOT / "index.xml").getroot().find("./category/reapack/version")
    for source in version.findall("source"):
        relative = unquote(urlsplit(source.text.strip()).path).split("/", 4)[4]
        target = PurePosixPath(source.get("file", "").replace("../", "", 1)).as_posix()
        yield ROOT / relative, target, "/darwin-" in target


def manifest(version, scripts):
    lines = ['NAME "STEMwerk"', 'AUTHOR "flarkAUDIO"', f'VERSION "{version}"',
             'URL "https://github.com/flarkflarkflark/STEMwerk-reaper"', 'INFO "STEMwerk-info.txt"', "OS_NO_WARN 1",
             "# Only the real actions go into the Action List."]
    lines += [f"SCRIPT_NO_REG {FOLDER}{folder}/*" for folder in ("_internal", "i18n", "vendor")]
    lines += [f"SCRIPT_NO_REG {FOLDER}{name}" for name in scripts]
    return "\n".join(lines) + "\n"


def main():
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--output", type=Path, required=True)
    parser.add_argument("--label", default="", help="for a test version, e.g. RC1")
    args = parser.parse_args()
    version = " ".join(filter(None, ((ROOT / "VERSION").read_text(encoding="utf-8").strip(), args.label)))
    files = list(payload())
    toolbar = (ROOT / "scripts/reaper/STEMwerk_Setup_Toolbar.lua").read_text(encoding="utf-8")
    actions = set(re.findall(r'"(STEMwerk[\w-]*\.lua)"', toolbar.split("local scriptFiles = {", 1)[1].split("}", 1)[0]))
    actions.add("STEMwerk_Setup_Toolbar.lua")
    others = sorted(target for _, target, _ in files
                    if "/" not in target and target.endswith((".lua", ".py", ".eel")) and target not in actions)
    build_info = subprocess.run(["python3", str(ROOT / "tools/generate_build_info.py"), "--output", "/dev/stdout"],
                                capture_output=True, text=True, check=True, cwd=ROOT).stdout
    args.output.parent.mkdir(parents=True, exist_ok=True)
    with zipfile.ZipFile(args.output, "w", zipfile.ZIP_DEFLATED, compresslevel=9) as package:
        package.writestr("reaper-package-info.txt", manifest(version, others))
        package.writestr("STEMwerk-info.txt", INFO.format(version=version))
        for source, target, mac_only in files:
            package.write(source, ("os_mac/" if mac_only else "") + FOLDER + target)
        for name in ("VERSION", "LICENSE"):
            if not any(target == name for _, target, _ in files):
                package.write(ROOT / name, FOLDER + name)
        package.writestr(FOLDER + "BUILD_INFO", build_info)
    print(f"{args.output}: {len(files)} files, {len(actions)} actions")


if __name__ == "__main__":
    main()

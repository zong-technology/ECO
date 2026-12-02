import argparse
import platform
import shutil
import sys
from importlib.metadata import PackagePath, distribution
from pathlib import Path

from packaging.requirements import Requirement
from packaging.utils import canonicalize_name


def is_notice(path: PackagePath) -> bool:
    return (
        not path.is_absolute()
        and ".." not in path.parts
        and (
            any(part.lower() == "licenses" for part in path.parts)
            or path.name.lower().startswith(("license", "copying", "notice"))
        )
    )


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("requirements", type=Path)
    parser.add_argument("destination", type=Path)
    args = parser.parse_args()

    python_license = Path(sys.base_prefix) / "LICENSE.txt"
    args.destination.mkdir(parents=True, exist_ok=True)
    shutil.copyfile(python_license, args.destination / "Python-LICENSE.txt")
    components = [f"Python {platform.python_version()}"]

    pending = [
        Requirement(line)
        for line in args.requirements.read_text(encoding="utf-8").splitlines()
        if line.strip() and not line.lstrip().startswith("#")
    ]
    pyinstaller = distribution("pyinstaller")
    components.append(f"PyInstaller {pyinstaller.version} (bootloader)")
    bootloader_license = next(path for path in pyinstaller.files if path.name == "COPYING.txt")
    shutil.copyfile(pyinstaller.locate_file(bootloader_license), args.destination / "PyInstaller-COPYING.txt")
    collected = set()
    while pending:
        requirement = pending.pop()
        if requirement.marker and not requirement.marker.evaluate():
            continue
        name = canonicalize_name(requirement.name)
        if name in collected:
            continue
        package = distribution(name)
        notices = [path for path in package.files or () if is_notice(path)]
        if not notices:
            raise RuntimeError(f"No license files found in the {name} {package.version} wheel")
        for path in notices:
            destination = args.destination / name / path
            destination.parent.mkdir(parents=True, exist_ok=True)
            shutil.copyfile(package.locate_file(path), destination)
        components.append(f"{package.metadata['Name']} {package.version}")
        pending.extend(Requirement(item) for item in package.requires or ())
        collected.add(name)

    (args.destination / "components.txt").write_text(
        "\n".join(sorted(components, key=str.lower)) + "\n", encoding="utf-8"
    )


if __name__ == "__main__":
    main()

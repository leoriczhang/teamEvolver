"""Build the standalone TE client without its server or third-party dependencies."""

import argparse
import shutil
import tempfile
import zipapp
from pathlib import Path
from zipfile import ZIP_DEFLATED, ZipFile


def write_skill_zip(source, client, target, license_file):
    """One installable Agent Skills folder with an embedded no-dependency client."""
    with ZipFile(target, "w", compression=ZIP_DEFLATED) as bundle:
        for path in sorted((source / "skill").rglob("*.md")):
            bundle.write(path, (Path("te-connect") / path.relative_to(source / "skill")).as_posix())
        bundle.write(client, "te-connect/scripts/te.pyz")
        bundle.write(license_file, "te-connect/LICENSE.txt")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("output", type=Path)
    parser.add_argument("--skill-zip", type=Path, help="Also export the self-contained te-connect Skill")
    parser.add_argument("--release", type=int, default=0,
                        help="Monotonically increasing client release number (0 for an unnumbered seed)")
    args = parser.parse_args()
    if not 0 <= args.release <= 2**53 - 1:
        parser.error("--release must be between 0 and 9007199254740991")
    if args.skill_zip and args.output.resolve() == args.skill_zip.resolve():
        parser.error("The client and Skill zip need separate paths")
    repo = Path(__file__).resolve().parents[1]
    source = repo / "teamEvolver" / "client"
    license_file = repo / "LICENSE"
    with tempfile.TemporaryDirectory() as tmp:
        root = Path(tmp)
        client_root = root / "teamEvolver" / "client"
        client_root.mkdir(parents=True)
        for module in sorted(source.glob("*.py")):
            shutil.copyfile(module, client_root / module.name)
        logos = repo / "web-ui" / "src" / "assets" / "runtime-logos"
        shutil.copytree(logos, client_root / "runtime-logos")
        (client_root / "_release.py").write_text(f"RELEASE = {args.release}\n", encoding="utf-8")
        for doc in sorted((source / "skill").rglob("*.md")):
            dest = client_root / doc.relative_to(source)
            dest.parent.mkdir(parents=True, exist_ok=True)
            shutil.copyfile(doc, dest)
        shutil.copyfile(license_file, root / "LICENSE.txt")
        (root / "teamEvolver" / "__init__.py").touch()
        (root / "__main__.py").write_text(
            "from teamEvolver.client.update_state import entrypoint\n\nraise SystemExit(entrypoint())\n",
            encoding="utf-8",
        )
        zipapp.create_archive(root, args.output, interpreter="/usr/bin/env python3", compressed=True)
    if args.skill_zip:
        write_skill_zip(source, args.output, args.skill_zip, license_file)


if __name__ == "__main__":
    main()

"""Stdlib-only launch state shared by portable clients, Skills and Hooks."""

import os
import re
import shutil
import sys
import tempfile
from pathlib import Path

from .local import ClientError, home, read_json


def directory():
    return home() / "client-update"


def state():
    value = read_json(directory() / "state.json", {})
    if not isinstance(value, dict):
        raise ClientError("Invalid TE client update state")
    return value


def seed():
    return directory() / "launcher.pyz"


def archive(record):
    if record is None:
        return seed()
    if not isinstance(record, dict):
        raise ClientError("Invalid TE client release record")
    version, digest = record.get("release"), record.get("sha256")
    if (type(version) is not int or version < 1 or not isinstance(digest, str)
            or not re.fullmatch(r"[a-f0-9]{64}", digest)):
        raise ClientError("Invalid TE client release record")
    return directory() / "releases" / f"{version}-{digest}.pyz"


def active(saved=None):
    saved = state() if saved is None else saved
    for record in (saved.get("active"), saved.get("previous")):
        if record and (path := archive(record)).is_file():
            return path
    return seed()


def replace_file(source, dest, *, public=False):
    dest.parent.mkdir(mode=0o755 if public else 0o700, parents=True, exist_ok=True)
    fd, temporary = tempfile.mkstemp(prefix=".te-update-", dir=dest.parent)
    try:
        with os.fdopen(fd, "wb") as out, source.open("rb") as inp:
            shutil.copyfileobj(inp, out)
            out.flush()
            os.fsync(out.fileno())
        if public:
            Path(temporary).chmod(0o644)
        os.replace(temporary, dest)
    finally:
        Path(temporary).unlink(missing_ok=True)


def entrypoint():
    """Run internal probes without dispatching; normal launches share one selected payload."""
    entry = Path(sys.argv[0]).resolve()
    args = sys.argv[1:]
    if args == ["__te_release_probe__"]:
        from .__main__ import build_parser
        from ._release import RELEASE

        build_parser()
        print(f"te-connect-release:{RELEASE}")
        return 0
    if entry.parent in {directory(), directory() / "releases"}:
        if args in (["__te_update_check__"], ["__te_update_scheduled__"]):
            from .updater import internal_check

            return internal_check(scheduled=args == ["__te_update_scheduled__"])
        if args == ["__te_update_skills__"]:
            from .updater import sync_managed_skills

            return sync_managed_skills()
        if args == ["__te_update_background__"]:
            from .updater import background_check

            return background_check()
    # The package's adjacent connection settings belong to this invocation,
    # rather than to the active signed archive in the shared client directory.
    command = (args[2:] if args[:1] == ["--profile"] else
               args[1:] if args and args[0].startswith("--profile=") else args)
    if entry.with_name("connection.json").is_file() and command[:1] in (["configure"], ["ui"]):
        from .__main__ import main

        return main()
    try:
        selected = active()
    except (ClientError, OSError):
        selected = entry
    # Every portable Skill entry uses this dispatch. The stored launcher is also
    # the seed payload, so it works offline and after a rollback.
    # An explicitly downloaded Skill can configure a new credential type even
    # when this machine still has an older launcher from a previous install.
    if (entry.suffix == ".pyz" and selected.is_file() and entry != selected and entry != seed()
            and entry.parent != directory() / "releases" and args[:1] in (["configure"], ["ui"])):
        from ._release import RELEASE

        record = state().get("active") or {}
        if RELEASE > record.get("release", 0):
            from .__main__ import main

            return main()
    if selected.is_file() and entry != selected:
        os.execv(sys.executable, [sys.executable, "-I", str(selected), *args])
    from .__main__ import main

    return main()

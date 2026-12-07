"""Prepare a run-owned MA workspace without touching the source TOS prefix."""

import re
from urllib.parse import urlsplit

from ..hooks import ReplayUnsupported

_BOOTSTRAP = """\
from pathlib import Path
import tempfile

def prepare(root, mountinfo):
    mounts = []
    for line in mountinfo.read_text().splitlines():
        left, separator, right = line.partition(" - ")
        fields = left.split()
        filesystem = right.split()
        if separator and len(fields) >= 6 and len(filesystem) >= 3 and fields[4] == str(root):
            mounts.append((fields[5].split(","), filesystem[2].split(",")))
    if len(mounts) != 1 or any("rw" not in options for options in mounts[0]):
        raise SystemExit("TE Replay scratch is not mounted read-write")

    # Check actual I/O even when the marker already exists, for example on a retry.
    with tempfile.NamedTemporaryFile(dir=root, prefix=".te-replay-write-") as probe:
        probe.write(b"te-replay")
        probe.flush()
        probe.seek(0)
        if probe.read() != b"te-replay":
            raise SystemExit("TE Replay scratch write probe did not round-trip")
    marker = root / ".mount"
    if not marker.is_file():
        with marker.open("xb") as output:
            output.write(b"te-replay\\n")
    if not marker.is_file():
        raise SystemExit("TE Replay scratch marker unavailable after initialization")
"""


def scratch_resource(record, owner):
    """Use the archived TOS location, replacing its working key with a run-owned key."""
    environment = (record.get("environment") or {}).get("config") or {}
    tos = environment.get("tos")
    source = record.get("source_tos_resources") or []
    explicit = record.get("isolated_scratch_resource")
    if not (tos or source or explicit):
        return {}
    if not re.fullmatch(r"[A-Za-z0-9_-]+", owner):
        raise ReplayUnsupported("Invalid Replay TOS scratch owner")
    key = f"te-replay/{owner}/"
    if explicit:
        if (explicit.get("type") != "tos" or explicit.get("access") != "read_write"
                or explicit.get("tos_key") != key):
            raise ReplayUnsupported("Replay TOS scratch must be an isolated, run-owned prefix")
        bucket, region = explicit.get("tos_bucket"), explicit.get("tos_region")
    elif source:
        locations = {(r.get("tos_bucket"), r.get("tos_region")) for r in source}
        if len(locations) != 1:
            raise ReplayUnsupported("Recorded Session has ambiguous TOS scratch locations")
        (bucket, region), = locations
    else:
        bucket = tos.get("bucket")
        host = urlsplit((record.get("config") or {}).get("ma_base_url") or "").hostname or ""
        match = re.fullmatch(r"ark\.([a-z]{2}-[a-z0-9-]+)\.volces\.com", host)
        region = tos.get("region") or (match[1] if match else "")
    if not all(isinstance(value, str) and value.strip() for value in (bucket, region)):
        raise ReplayUnsupported("Recorded TOS scratch bucket or region is unavailable")
    original = [(r.get("tos_bucket"), r.get("tos_key")) for r in source]
    if tos:
        original.append((tos.get("bucket"), tos.get("prefix")))
    for source_bucket, source_prefix in original:
        if source_bucket != bucket:
            continue
        prefix = (source_prefix or "").rstrip("/")
        if not prefix or key.startswith(prefix + "/") or (prefix + "/").startswith(key):
            raise ReplayUnsupported("Replay TOS scratch prefix overlaps source storage")
    return {"type": "tos", "access": "read_write", "tos_bucket": bucket,
            "tos_region": region, "tos_key": key}


def scratch_environment(config):
    original = config.get("setup_script") or ""
    # Run in a subshell so the source script retains its shell options and cwd.
    script = (
        "(\ntimeout -k 2s 15s python3 - <<'TE_REPLAY_SCRATCH'\n" + _BOOTSTRAP
        + '\nprepare(Path("/mnt/session/storage"), Path("/proc/self/mountinfo"))\n'
        + "TE_REPLAY_SCRATCH\n) || exit 1\n" + original
    )
    if len(script.encode()) > 262144:
        raise ReplayUnsupported("Replay scratch bootstrap exceeds MA setup_script limit")
    return {**config, "setup_script": script}

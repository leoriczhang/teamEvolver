"""Create and publish signed te-connect releases to a static TUF repository."""

import argparse
import hashlib
import subprocess
import sys
from datetime import datetime, timedelta, timezone
from pathlib import Path
from tempfile import TemporaryDirectory

from securesystemslib.signer import CryptoSigner
from tuf.api.exceptions import RepositoryError
from tuf.api.metadata import Metadata, MetaFile, Root, Snapshot, TargetFile, Targets, Timestamp

from teamEvolver.client.capture import exclusive
from teamEvolver.client.local import ClientError
from teamEvolver.client.update_state import replace_file
from teamEvolver.client.updater import MAX_RELEASE, MAX_TARGET, TARGET, _probe

ROLES = ("root", "targets", "snapshot", "timestamp")


def _write(path, data, *, public=False):
    with TemporaryDirectory() as directory:
        prep = Path(directory) / "artifact"
        prep.write_bytes(data)
        replace_file(prep, path, public=public)


def _signed(obj, signer):
    envelope = Metadata(obj)
    envelope.sign(signer)
    return envelope


def initialize(repo, keys):
    root_path = repo / "metadata/1.root.json"
    if root_path.exists() or any((keys / f"{role}.pem").exists() for role in ROLES):
        raise ValueError("This repository or key directory is already initialized")
    root = Root(expires=datetime.now(timezone.utc) + timedelta(days=365), consistent_snapshot=True)
    signers = {role: CryptoSigner.generate_ed25519() for role in ROLES}
    for role, signer in signers.items():
        root.add_key(signer.public_key, role)
        _write(keys / f"{role}.pem", signer.private_bytes)
    raw = _signed(root, signers["root"]).to_bytes()
    _write(root_path, raw, public=True)
    print(f"Trusted root: {root_path}\nSHA-256: {hashlib.sha256(raw).hexdigest()}")


def publish(repo, keys, archive, release):
    if not 1 <= release <= MAX_RELEASE or not 0 < archive.stat().st_size <= MAX_TARGET:
        raise ValueError("Invalid client release number or archive size")
    with TemporaryDirectory() as stage:
        # Freeze the source bytes across the startup probe, hash and upload.
        source = Path(stage) / TARGET
        replace_file(archive, source)
        if _probe(source) != release:
            raise ValueError("The archive release must match the signed release number; rebuild with --release")
        return _publish(repo, keys, source, release)


def _publish(repo, keys, source, release):
    meta = repo / "metadata"
    now = datetime.now(timezone.utc)
    root = Metadata.from_file(str(max(meta.glob("[0-9]*.root.json"), key=_version)))
    root.verify_delegate("root", root)
    if root.signed.is_expired(now):
        raise ValueError("The TUF root metadata has expired")
    signers = {}
    for role in ROLES[1:]:
        rolespec = root.signed.roles[role]
        if rolespec.threshold != 1 or len(rolespec.keyids) != 1:
            raise ValueError(f"{role} must use one key for this publisher; use external TUF signing otherwise")
        signers[role] = CryptoSigner.from_priv_key_uri(f"file2:{keys / (role + '.pem')}",
                                                       root.signed.keys[rolespec.keyids[0]])

    timestamp_path = meta / "timestamp.json"
    target = TargetFile.from_file(TARGET, str(source), ["sha256"])
    target.unrecognized_fields["custom"] = {"release": release}
    if timestamp_path.is_file():
        current = Metadata.from_file(str(timestamp_path)).signed
        snapshot = Metadata.from_file(str(meta / f"{current.snapshot_meta.version}.snapshot.json")).signed
        targets = Metadata.from_file(str(meta / f"{snapshot.meta['targets.json'].version}.targets.json")).signed
        prior = targets.targets[TARGET]
        if release < prior.custom["release"] or (release == prior.custom["release"] and target.hashes != prior.hashes):
            raise ValueError("A release number is immutable; build a higher release for changed bytes")
    version = 1 + max((_version(path) for path in meta.glob("[0-9]*.*.json")
                       if path.name.endswith((".targets.json", ".snapshot.json"))), default=0)
    targets = _signed(Targets(version, expires=now + timedelta(days=90), targets={TARGET: target}),
                      signers["targets"])
    snapshot = _signed(Snapshot(version, expires=now + timedelta(days=30),
                                meta={"targets.json": MetaFile.from_data(version, targets.to_bytes(), ["sha256"])}),
                       signers["snapshot"])
    timestamp = _signed(Timestamp(version, expires=now + timedelta(days=7),
                                  snapshot_meta=MetaFile.from_data(version, snapshot.to_bytes(), ["sha256"])),
                        signers["timestamp"])
    for role, envelope in (("targets", targets), ("snapshot", snapshot), ("timestamp", timestamp)):
        root.verify_delegate(role, envelope)
    target_path = repo / "targets" / f"{target.hashes['sha256']}.{TARGET}"
    replace_file(source, target_path, public=True)
    _write(meta / f"{version}.targets.json", targets.to_bytes(), public=True)
    _write(meta / f"{version}.snapshot.json", snapshot.to_bytes(), public=True)
    # Publish the latest pointer only once all the files it refers to exist.
    _write(timestamp_path, timestamp.to_bytes(), public=True)
    return version


def _version(path):
    return int(path.name.split(".", 1)[0])


def refresh(repo, keys):
    """Renew the current signed release without trusting loose metadata or target files."""
    meta = repo / "metadata"
    root = Metadata.from_file(str(max(meta.glob("[0-9]*.root.json"), key=_version)))
    root.verify_delegate("root", root)
    timestamp = Metadata.from_file(str(meta / "timestamp.json"))
    root.verify_delegate("timestamp", timestamp)
    snapshot_bytes = (meta / f"{timestamp.signed.snapshot_meta.version}.snapshot.json").read_bytes()
    timestamp.signed.snapshot_meta.verify_length_and_hashes(snapshot_bytes)
    snapshot = Metadata.from_bytes(snapshot_bytes)
    root.verify_delegate("snapshot", snapshot)
    ref = snapshot.signed.meta["targets.json"]
    targets_bytes = (meta / f"{ref.version}.targets.json").read_bytes()
    ref.verify_length_and_hashes(targets_bytes)
    targets = Metadata.from_bytes(targets_bytes)
    root.verify_delegate("targets", targets)
    target = targets.signed.targets[TARGET]
    source = repo / "targets" / f"{target.hashes['sha256']}.{TARGET}"
    with source.open("rb") as stream:
        target.verify_length_and_hashes(stream)
    release = target.custom["release"]
    return release, publish(repo, keys, source, release)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--repository", type=Path, required=True, help="Public static files directory")
    parser.add_argument("--keys", type=Path, required=True, help="Private signing directory (outside the web root)")
    commands = parser.add_subparsers(dest="command", required=True)
    commands.add_parser("init")
    commands.add_parser("refresh", help="Renew metadata for the currently published release")
    release = commands.add_parser("publish")
    release.add_argument("--archive", type=Path, required=True)
    release.add_argument("--release", type=int, required=True)
    args = parser.parse_args()
    repo, keys = args.repository.resolve(), args.keys.resolve()
    if repo == keys or keys.is_relative_to(repo) or repo.is_relative_to(keys):
        parser.error("The private keys and public repository must be separate directories")
    keys.mkdir(parents=True, exist_ok=True, mode=0o700)
    if keys.stat().st_mode & 0o077:
        parser.error("The signing directory must be private (chmod 700)")
    try:
        with exclusive(keys / "publish.lock"):
            if args.command == "init":
                initialize(repo, keys)
            else:
                if args.command == "refresh":
                    number, version = refresh(repo, keys)
                else:
                    number, version = args.release, publish(repo, keys, args.archive, args.release)
                print(f"Published te-connect release {number} (TUF metadata {version})")
    except (ClientError, OSError, RepositoryError, ValueError, subprocess.TimeoutExpired) as exc:
        parser.exit(1, f"Publish failed: {exc}\n")
    return 0


if __name__ == "__main__":
    sys.exit(main())

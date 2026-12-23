"""Opt-in python-tuf updates for the portable TE client."""

import hashlib
import json
import os
import re
import subprocess
import sys
import tempfile
import time
from contextlib import ExitStack
from pathlib import Path
from urllib.error import HTTPError
from urllib.parse import urlsplit
from urllib.request import ProxyHandler, build_opener
from zipfile import BadZipFile, ZipFile

from . import bundles
from . import update_state as local
from .capture import exclusive
from .http import NoRedirect
from .local import ClientError, atomic_json, config, home, normalized_url, profile_key, read_json

CHECK_INTERVAL = 60 * 60
MAX_TARGET = 16 * 1024 * 1024
MAX_ROOT = 512_000
MAX_RELEASE = 2**53 - 1
TARGET = "te.pyz"


def _save(state):
    atomic_json(local.directory() / "state.json", state)


def _lock(*, wait=False):
    return exclusive(local.directory() / "update.lock", wait=wait)


def _probe(archive, *, python=sys.executable):
    result = subprocess.run([python, "-I", str(archive), "__te_release_probe__"],
                            capture_output=True, text=True, timeout=15)
    match = re.fullmatch(r"te-connect-release:(\d+)\n", result.stdout)
    if result.returncode or not match:
        raise ClientError("The portable TE client did not pass its startup check")
    return int(match[1])


def _python(path):
    # Do not resolve the venv interpreter symlink: its path selects pyvenv.cfg.
    path = path.expanduser().absolute()
    check = subprocess.run([str(path), "-I", "-c",
                            "from tuf.ngclient import Updater; "
                            "from securesystemslib.signer import CryptoSigner; "
                            "from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PublicKey"],
                           capture_output=True, timeout=15)
    if check.returncode:
        raise ClientError("The verifier Python needs python-tuf and the securesystemslib crypto extra")
    return str(path)


def enable(a):
    url = normalized_url(a.repository)
    parsed = urlsplit(url)
    if parsed.scheme != "https" and parsed.hostname not in {"localhost", "127.0.0.1", "::1"}:
        raise ClientError("The update repository requires HTTPS (HTTP is allowed on loopback only)")
    root = a.root.expanduser()
    with root.open("rb") as stream:
        anchor = stream.read(MAX_ROOT + 1)
    expected = a.root_sha256.lower()
    if len(anchor) > MAX_ROOT or hashlib.sha256(anchor).hexdigest() != expected:
        raise ClientError("Trusted root SHA-256 does not match the operator's fingerprint")
    python = _python(a.verifier_python)
    validation = subprocess.run(
        [python, "-I", "-c",
         "import sys; from tuf.api.metadata import Metadata, Root; "
         "m = Metadata.from_bytes(sys.stdin.buffer.read()); "
         "assert isinstance(m.signed, Root); m.verify_delegate('root', m)"],
        input=anchor, capture_output=True, timeout=15,
    )
    if validation.returncode:
        raise ClientError("The trusted file is not valid TUF root metadata")
    with _lock(wait=True):
        state = local.state()
        if state and (state.get("repository"), state.get("root_sha256")) != (url, expected):
            raise ClientError("This client is already enrolled in a different update channel")
        if not state:
            source = Path(sys.argv[0]).resolve()
            if source.suffix != ".pyz" or not source.is_file():
                raise ClientError("Client auto-update requires the portable te.pyz distribution")
            seed_release = _probe(source)
            local.replace_file(source, local.seed())
            state = {"repository": url, "root_sha256": expected, "seed_release": seed_release,
                     "highest_release": seed_release}
            # Store the exact bytes that were fingerprinted and checked above.
            _write_anchor(anchor)
        state.update(enabled=True, verifier_python=python, runtime_python=sys.executable, last_check=None)
        _save(state)
    return status()


def _write_anchor(data):
    with tempfile.NamedTemporaryFile(dir=local.directory(), delete=False) as stream:
        temporary = Path(stream.name)
        try:
            stream.write(data)
            stream.flush()
            os.fsync(stream.fileno())
        except OSError:
            stream.close()
            temporary.unlink(missing_ok=True)
            raise
    try:
        os.replace(temporary, local.directory() / "trusted-root.json")
    finally:
        temporary.unlink(missing_ok=True)


def status():
    state = local.state()
    selected = local.active(state)
    record = next((row for row in (state.get("active"), state.get("previous"))
                   if row and local.archive(row) == selected), {})
    prior = state.get("previous") or {}
    return {"enabled": state.get("enabled", False), "repository": state.get("repository"),
            "active_release": record.get("release", state.get("seed_release", running_release())),
            "previous_release": prior.get("release", state.get("seed_release")) if state.get("can_rollback") else None,
            "highest_release": state.get("highest_release"), "last_check": state.get("last_check"),
            "result": state.get("result"), "managed_skills": state.get("managed_skills")}


def _run_args(state, *, scheduled=False):
    command = "__te_update_scheduled__" if scheduled else "__te_update_check__"
    return [state["verifier_python"], "-I", str(local.active(state)), command]


def scheduled_check():
    """Best effort: no network or dependency imports in the worker/foreground command."""
    try:
        state = local.state()
        if state.get("enabled") and time.time() - (state.get("last_check") or 0) >= CHECK_INTERVAL:
            subprocess.Popen([sys.executable, "-I", str(local.active(state)), "__te_update_background__"],
                             cwd=local.directory(), stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL,
                             stderr=subprocess.DEVNULL, start_new_session=True)
    except (OSError, ClientError):
        pass


def _record_check_failure(state, reason):
    try:
        with _lock():
            current = local.state()
            if current.get("enabled") and (current.get("last_check") == state.get("last_check")
                                           or current.get("result") == "CHECKING"):
                current.update(last_check=time.time(), result=reason)
                _save(current)
    except (OSError, ClientError):
        pass


def _execute_check(state, *, scheduled=False):
    try:
        return subprocess.run(_run_args(state, scheduled=scheduled), capture_output=True, timeout=120).returncode
    except (OSError, subprocess.TimeoutExpired) as exc:
        reason = "CHECK_TIMED_OUT" if isinstance(exc, subprocess.TimeoutExpired) else "VERIFIER_UNAVAILABLE"
        _record_check_failure(state, reason)
        return 1


def background_check():
    state = local.state()
    if not state.get("enabled") or time.time() - (state.get("last_check") or 0) < CHECK_INTERVAL:
        return 0
    return _execute_check(state, scheduled=True)


def command(a):
    try:
        if a.action == "enable":
            return enable(a)
        if a.action == "check":
            state = local.state()
            if not state.get("enabled"):
                raise ClientError("Client auto-update is disabled")
            if _execute_check(state):
                raise ClientError(f"Client update check failed: {status().get('result') or 'VERIFIER_UNAVAILABLE'}")
        elif a.action in {"disable", "rollback"}:
            with _lock(wait=True):
                state = local.state()
                if state and a.action == "disable":
                    state["enabled"] = False
                    _save(state)
                if a.action == "rollback":
                    if not state.get("can_rollback"):
                        raise ClientError("There is no previous verified TE client release")
                    previous = local.archive(state.get("previous"))
                    _probe(previous)
                    state.update(active=state.get("previous"), previous=None, can_rollback=False, result="ROLLED_BACK")
                    _save(state)
                    _try_refresh_skills(state)
        return status()
    except subprocess.TimeoutExpired as exc:
        raise ClientError("The local TE updater exceeded its startup or check budget") from exc


def _verified_target(state, temp):
    from tuf.api.exceptions import DownloadError, DownloadHTTPError
    from tuf.ngclient import FetcherInterface, Updater

    url = state["repository"]
    parsed = urlsplit(url)
    handlers = [NoRedirect()]
    if parsed.hostname in {"localhost", "127.0.0.1", "::1"}:
        handlers.append(ProxyHandler({}))
    opener = build_opener(*handlers)
    deadline = time.monotonic() + 60

    class Fetcher(FetcherInterface):
        def _fetch(self, address):
            if not address.startswith(url + "/"):
                raise DownloadError("Unexpected update origin")
            if time.monotonic() >= deadline:
                raise DownloadError("Update download budget exhausted")
            try:
                with opener.open(address, timeout=8) as response:
                    while time.monotonic() < deadline:
                        chunk = response.read1(64 * 1024)
                        if not chunk:
                            return
                        yield chunk
                    raise DownloadError("Update download budget exhausted")
            except HTTPError as exc:
                exc.close()
                raise DownloadHTTPError("Update server returned an HTTP error", exc.code) from None
            except OSError as exc:
                raise DownloadError("Update repository is unreachable") from exc

    cache = local.directory() / "metadata"
    cache.mkdir(exist_ok=True, mode=0o700)
    anchor = None
    if not (cache / "root.json").exists():
        anchor = (local.directory() / "trusted-root.json").read_bytes()
        if hashlib.sha256(anchor).hexdigest() != state["root_sha256"]:
            raise ClientError("Trusted update root changed")
    updater = Updater(str(cache), url + "/metadata/", target_base_url=url + "/targets/", fetcher=Fetcher(),
                      bootstrap=anchor)
    updater.refresh()
    target = updater.get_targetinfo(TARGET)
    if target is None:
        return "NO_RELEASE", None
    release = (target.custom or {}).get("release") if isinstance(target.custom, dict) else None
    digest = target.hashes.get("sha256")
    if (type(release) is not int or not 1 <= release <= MAX_RELEASE or not isinstance(digest, str)
            or not re.fullmatch(r"[a-f0-9]{64}", digest) or not 0 < target.length <= MAX_TARGET):
        return "INVALID_RELEASE", None
    if release <= state["highest_release"]:
        if release < state["highest_release"]:
            return "OLDER_RELEASE", None
        return ("CURRENT" if status()["active_release"] == release else "SKIPPED_ROLLED_BACK_RELEASE"), None
    updater.download_target(target, filepath=str(temp))
    # TUF checks length, hash and signatures before the archive is ever run.
    if _probe(temp, python=state.get("runtime_python", sys.executable)) != release:
        return "FAILED_STARTUP_CHECK", None
    return "UPDATED", {"release": release, "sha256": digest}


def _refresh_skills(state):
    """Use the selected release's documents; never replace unrecognized or locally edited copies."""
    result = subprocess.run([state.get("runtime_python", sys.executable), "-I", str(local.active(state)),
                             "__te_update_skills__"],
                            capture_output=True, text=True, timeout=20)
    state["managed_skills"] = json.loads(result.stdout) if not result.returncode else "SYNC_FAILED"
    _save(state)


def _try_refresh_skills(state):
    try:
        _refresh_skills(state)
    except (OSError, ValueError, subprocess.TimeoutExpired):
        state["managed_skills"] = "SYNC_FAILED"
        _save(state)


def sync_managed_skills():
    summary = {"updated": 0, "skipped": 0, "deferred": 0}
    paths = sorted(path for path in (home() / "profiles").glob("*")
                   if (path / "config.json").is_file() or (path / "skills.json").is_file())
    with ExitStack() as locks:
        # Profiles may point at the same Skills directory, so protect all
        # their active retry payloads before changing any document.
        for path in paths:
            try:
                base = profile_key(path.name)
                locks.enter_context(exclusive(base / "capture.lock"))
                summary["deferred"] += int(_pending_uploads(base))
            except (ClientError, OSError):
                summary["deferred"] += 1
        if not summary["deferred"]:
            _refresh_skill_copies(paths, summary)
    print(json.dumps(summary))
    return 0


def _release_copy_check():
    """Recognize exact on-disk copies of previously verified packages or the enrolled seed."""
    scripts, document_sets, file_digests, licenses = set(), set(), {}, set()
    cached = sorted(local.directory().glob("releases/*.pyz"),
                    key=lambda p: int(p.name.split("-", 1)[0]) if p.name.split("-", 1)[0].isdigit() else 0)
    for path in [local.seed(), *cached[-20:]]:
        try:
            if not path.is_file() or path.stat().st_size > MAX_TARGET:
                continue
            digest = hashlib.sha256(path.read_bytes()).hexdigest()
            if path != local.seed() and not path.name.endswith(f"-{digest}.pyz"):
                continue
            with ZipFile(path) as archive:
                prefix = "teamEvolver/client/skill/"
                docs = {name[len(prefix):]: archive.read(name) for name in archive.namelist()
                        if name.startswith(prefix) and name.endswith(".md")}
                if "SKILL.md" not in docs:
                    continue
                license_text = archive.read("LICENSE.txt")
            scripts.add(digest)
            document_sets.add(frozenset(docs))
            for name, data in docs.items():
                file_digests.setdefault(name, set()).add(hashlib.sha256(data).hexdigest())
            licenses.add(hashlib.sha256(license_text).hexdigest())
        except (BadZipFile, KeyError, OSError):
            continue

    def matches(files):
        script = files.get("scripts/te.pyz")
        if script is None or hashlib.sha256(script).hexdigest() not in scripts:
            return False
        docs = {name: data for name, data in files.items() if name not in {"scripts/te.pyz", "LICENSE.txt"}}
        # Some installations replaced only SKILL.md or its references. Allow
        # that combination only when every byte still matches a trusted release.
        return (frozenset(docs) in document_sets
                and all(hashlib.sha256(data).hexdigest() in file_digests[name] for name, data in docs.items())
                and ("LICENSE.txt" not in files or hashlib.sha256(files["LICENSE.txt"]).hexdigest() in licenses))

    return matches


def _refresh_skill_copies(paths, summary):
    targets = {}
    for base in paths:
        profile = base.name
        try:
            for name, item in read_json(base / "skills.json", {}).items():
                target = Path(name)
                if target.is_absolute() and target.name == "te-connect" and item.get("name") == "te-connect":
                    _, hashes = targets.setdefault(target, (profile, set()))
                    hashes.add(item.get("tree_sha256"))
            if not (base / "config.json").exists():
                continue
            cfg = config(profile)
            roots = set(bundles.configured_dests(cfg).values())
            for runtime in cfg.get("runtimes") or [cfg.get("runtime")]:
                try:
                    roots.add(str(bundles.default_skill_dir(runtime)))
                except ClientError:
                    continue  # App-imported Skills are not filesystem destinations.
            for root in roots:
                target = Path(root).expanduser().resolve() / "te-connect"
                targets.setdefault(target, (profile, set()))
        except (ClientError, AttributeError, OSError):
            summary["skipped"] += 1
    matches = _release_copy_check()
    for target, (profile, hashes) in targets.items():
        if not target.exists() and not target.is_symlink():
            continue
        try:
            summary["updated"] += int(bundles.refresh_entrypoint(profile, target, matches, known_hashes=hashes))
        except (ClientError, OSError) as exc:
            summary["skipped"] += 1
            summary.setdefault("skipped_paths", {})[str(target)] = str(exc)


def _pending_uploads(base):
    """Changing a Skill that was observed in an unacknowledged Session may change its retry payload."""
    return any((base / "capture-pending" / (path.name.split(".", 1)[0] + ".json")).is_file()
               for path in (base / "capture-inbox").glob("*.json"))


def running_release():
    try:
        from ._release import RELEASE

        return RELEASE
    except ImportError:
        return None


def internal_check(*, scheduled=False):
    try:
        with _lock():
            state = local.state()
            if not state.get("enabled"):
                return 1
            if scheduled and time.time() - (state.get("last_check") or 0) < CHECK_INTERVAL:
                return 0
            state.update(last_check=time.time(), result="CHECKING")
            _save(state)
            try:
                from tuf.api import exceptions
            except ImportError:
                state["result"] = "VERIFIER_UNAVAILABLE"
                _save(state)
                return 1
            with tempfile.TemporaryDirectory(dir=local.directory()) as stage:
                temp = Path(stage) / TARGET
                try:
                    result, record = _verified_target(state, temp)
                    if record:
                        local.replace_file(temp, local.archive(record))
                        state.update(active=record, previous=state.get("active"), can_rollback=True,
                                     highest_release=record["release"])
                except (exceptions.RepositoryError, exceptions.DownloadError) as exc:
                    result = f"TUF_{type(exc).__name__}"
                except (subprocess.TimeoutExpired, ClientError):
                    result = "FAILED_STARTUP_CHECK"
                except (OSError, ValueError):
                    result = "LOCAL_UPDATE_ERROR"
            state["result"] = result
            _save(state)
            managed = state.get("managed_skills")
            if result in {"UPDATED", "CURRENT"} or (isinstance(managed, dict) and managed.get("deferred")):
                _try_refresh_skills(state)
            return 0 if result in {"NO_RELEASE", "CURRENT", "OLDER_RELEASE", "UPDATED",
                                   "SKIPPED_ROLLED_BACK_RELEASE"} else 1
    except (OSError, ClientError):
        return 1

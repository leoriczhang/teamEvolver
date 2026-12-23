# Signed te-connect updates

The portable `te-connect` client uses [Python TUF](https://theupdateframework.readthedocs.io/en/latest/) to verify centrally published releases. After one-time enrollment, the client checks and applies new releases without another ZIP download. Connections, credentials, capture authorizations, pending Sessions and receipts remain under the same client data directory. Team Skill sync remains separate.

## Create a channel and publish a release

Run the following from the TE repository on a release machine. Keep the signing keys outside the public repository.

```bash
python3 -m venv .venv-te-tuf
.venv-te-tuf/bin/python -m pip install -r scripts/te_client_tuf_requirements.txt
.venv-te-tuf/bin/python -m scripts.te_client_tuf \
  --repository /srv/te-client-releases --keys /private/te-client-signing init

python3 scripts/te_client_zipapp.py te.pyz --skill-zip te-connect.zip --release 1
.venv-te-tuf/bin/python -m scripts.te_client_tuf \
  --repository /srv/te-client-releases --keys /private/te-client-signing \
  publish --archive te.pyz --release 1
```

- Serve `metadata/` and `targets/` from a read-only static site, existing HTTPS proxy, or object store. The client repository URL is their HTTPS parent, such as `https://te.example.com/client-updates`. There is no new TE API route and no tenant Key. The Agent host must trust any private CA. Plain HTTP is allowed only on loopback.
- Publish only the public repository. Keep the signing keys on a controlled release machine; move `root.pem` offline after initialization, as regular releases do not need it. Distribute the public `metadata/1.root.json` and its SHA-256 over a trusted channel independent of the update site.
- Give each new archive a higher release number. Set `TE_CLIENT_RELEASE` for the official offline build. Replace `publish --archive … --release …` with `refresh` to renew the current release without changing its number. Renew the timestamp before its seven-day expiry. Avoid long caching for `timestamp.json`; upload it last when mirroring to a CDN or object store, and retain the versioned files. Rotate root metadata before its one-year expiry using the TUF root rotation workflow.
- Keep the local connection configuration, authorization and queue formats compatible across releases so pending work and rollbacks remain usable.

## Enroll and check from the Agent host

Use a dedicated interpreter with `scripts/te_client_tuf_requirements.txt` installed. The regular portable client has no dependency on that environment, and background checks never run `pip`. This version of Python TUF uses symlinks in its trust cache, so Windows hosts must be able to create symlinks.

```bash
python3 /path/to/te.pyz update enable \
  --repository https://te.example.com/client-updates \
  --root /trusted/path/1.root.json --root-sha256 "operator-provided-sha256" \
  --verifier-python /path/to/.venv-te-tuf/bin/python
python3 /path/to/te.pyz update check
python3 /path/to/te.pyz update status
```

If the existing client has no `update` command, replace or reimport `te-connect.zip` once. Run `configure` from the new version if any Hooks still point at the old client, and stop the old capture worker before starting the new one. You do not need to reenter the Key. Once enrolled, the capture worker and `te status` trigger background checks, up to once an hour per client data directory. Machines without a running worker or CLI invocation check the next time they start. A worker switches after finishing its current cycle; Hooks do not make update requests.

The updater verifies signed metadata and target integrity and checks that the new client starts before activating it. TE-managed, unedited Skill files receive updated documentation. Updates to those files wait for pending upload retries so the retry payload stays intact. Desktop app copies managed through in-app import still need reimporting for documentation changes; an open Agent Session may also need to be restarted. A new portable Skill entry that can run locally and uses the same client data directory launches the selected client release.

Update checks also reconcile stale `te-connect` files in configured directories when the client release is already current. The install record must match, or the directory layout and every file must match trusted releases cached locally. Modified or unrecognized copies are preserved; `update status` reports their paths and reasons in `managed_skills.skipped_paths`.

`update status` shows the selected release and latest check result. `update rollback` restores the previous release and blocks that newer release from being reinstalled; a higher release can still be applied. `update disable` pauses checks and keeps the active release. Re-enrolling in the same channel preserves the version and trusted cache.

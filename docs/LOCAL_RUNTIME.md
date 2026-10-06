# Local Runtime

This preview runs on your computer. It does not create a hosted instance. Saves stay in SQLite; a remote model still receives the context needed to generate a turn. Model-profile API keys currently reside in the private database, without field-level encryption.

## Start and Isolate

Use the Python 3.12 environment from the README:

```bash
python -m one_person_dnd --no-browser
```

The default listener is `127.0.0.1:8000`, with no login requirement. Non-loopback listening requires explicit `--allow-non-loopback`; that flag acknowledges exposure, not authentication. Do not expose saves or model settings to an untrusted network.

For a separate preview or recovery copy, select an independent private directory and an unused port:

```bash
DND_DATA_DIR=/absolute/private/dnd-preview \
  python -m one_person_dnd --port 8010 --no-browser
```

An empty directory starts with independent data. To inspect existing saves, first make a consistent backup into the preview directory; do not point a second process at the original live database.

| Setting | Local behavior |
| --- | --- |
| `DND_DATA_DIR` | Overrides the data directory and moves the default INI into it. Unset: repository `.one_person_dnd/`. |
| `DND_CONFIG_PATH` | Independently overrides the INI path. Unset without DATA_DIR: repository `api_config.ini`. |
| `--port` / `PORT` | CLI port wins, then the environment variable, then INI/default. Valid range: 1-65535. |

Paths can contain story text and secrets. Keep them private and outside Git. Model settings, active campaign/session and database must belong to the same intended copy.

## Optional Access Protection

Owner access protection is **off by default**. Explicit `DND_AUTH_REQUIRED=1` enables a shared-password, single-owner session; it is not a ChatGPT account login or a multi-user service.

Generate a salted password hash without placing a password in shell arguments:

```bash
python -m one_person_dnd.web.auth hash-password
```

Supply `DND_AUTH_PASSWORD_HASH` and a random `DND_AUTH_SESSION_SECRET` of at least 32 characters through a private local startup environment. Never commit them or print them in logs. Missing or invalid required settings refuse startup before database initialization.

Secure cookies are the default. `DND_PUBLIC_ORIGIN` is a trusted full origin configured by the owner, not a browser-supplied proxy header. Protected writes require the matching Origin; login and logout also require CSRF. All business pages, API, static files and SSE require a valid session. `/healthz` returns only `ok` and does not prove a model is ready.

Only for isolated loopback HTTP testing, with the hash and secret already supplied privately:

```bash
DND_AUTH_REQUIRED=1 DND_AUTH_COOKIE_SECURE=0 \
  DND_PUBLIC_ORIGIN=http://127.0.0.1:8010 \
  python -m one_person_dnd --host 127.0.0.1 --port 8010 --no-browser
```

Insecure cookies are rejected for non-loopback access. Non-loopback protection requires an explicitly configured HTTPS access boundary; this preview does not set one up. Same-origin write protection alone is not login authentication.

Use one application process/worker for each data directory. Sessions and login throttling are process-local; logout revokes old cookies, and restarting requires login again. Sessions expire after 12 hours. Shared SQLite/INI plus fixed session secrets do not provide a multi-worker contract.

## Backup and Restore

1. Stop the writer before an offline copy, or use SQLite `Connection.backup()` for a consistent online backup. Copying only a live `.sqlite3` file while ignoring WAL is not safe.
2. Back up the matching INI as well as the database. Both copies may contain secrets; do not put them in the repository or an anonymous download path.
3. Restore into a new private directory first. Check `PRAGMA integrity_check` and `PRAGMA foreign_key_check`, then verify the intended campaign, character, story and pending changes. Keep the original untouched until this succeeds.
4. Before replacing real data, retain its current backup and stop the original writer. Code rollback does not automatically undo a schema migration. In-game snapshot restore and whole-database recovery are different operations.

The isolated recovery test in `tests/test_data_recovery.py` uses a live WAL backup and checks the complete SQL dump and active-session configuration. That demonstrates the local recovery path, not recovery of every real save.

## Clean Wheel

Build from a clean checkout or disposable source staging, not a reused `build/lib` directory. Stale build output can reintroduce a deleted vendor asset.

```bash
python -m pip wheel --no-deps --no-build-isolation \
  --wheel-dir /absolute/isolated/wheels /absolute/clean/source
```

Staging should contain only `src/one_person_dnd/`, `pyproject.toml`, `requirements.txt`, `README.md`, `LICENSE`, `THIRD_PARTY_NOTICES.md` and `LICENSES/`; exclude runtime INI/DB, keys, old build output and local agent tools. Compare Python files, templates, static assets and licenses byte-for-byte in both directions, including unexpected extra files, then install the wheel in an isolated environment and smoke-test real pages/assets.

Keep dependency security fixes and vendor licenses together; do not restore the deleted old DOMPurify resource. A successful package build is not proof of stable narrative quality. Current release evidence is recorded in [Release Acceptance](research/2026-10-06-release-acceptance.md).

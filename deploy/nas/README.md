# UGREEN NAS Candidate

Status (2026-10-08): the candidate runs healthy on a DXP4800 Plus (x86_64, UGOS 1.19.1.0126). Fixed HTTPS UGREENlink login, protected pages, browser layouts and this batch of synthetic data across one DND-container restart passed. The owner's newly configured private DeepSeek profile passed a connection test and published one non-check observation turn, retained after reload. Intermediate SSE stage delivery, reconnect/long-timeout behavior, model configuration across another restart, real-phone NAS app use and extended gameplay remain unverified. This setup does not create a cloud service or expose an unauthenticated public endpoint.

## Boundaries

- Python 3.12 official slim image; `linux/amd64` target. The builder makes wheels and the runtime installs them, without editable source imports. Dockerfile-specific ignore rules allow only package source/assets, build metadata, README, licenses and the entrypoint into the build context. INI, live SQLite, local tools, old build output and secrets are excluded.
- UID/GID 10001, read-only root filesystem, writable `/data` volume and bounded `/tmp`. One launcher process, no host network, privileged mode, Docker socket or extra capabilities. A dedicated bridge allows outbound model requests. CPU, memory, PID and rotated log limits are explicit.
- Owner authentication and secure cookies are mandatory. Missing origin/hash/secret refuses startup; the application's existing validation also rejects invalid hashes, short secrets and non-HTTPS origins before database initialization. UGREEN account access is not a substitute for this app's owner login.
- Publication is only `127.0.0.1:8010` on the NAS. The fixed HTTPS UGREEN proxy path has passed owner login, synthetic UI writes/reads and one published observation turn through this listener; broader Cookie/Origin security checks and intermediate SSE/reconnect behavior still require NAS verification. Do not change it to `0.0.0.0` merely to bypass an access failure.
- Health checks only request `/healthz`; `ok` does not demonstrate working auth, model connectivity or gameplay. Named volume `one-person-dnd-nas-data` keeps independent saves/configuration; do not share it with another writer or copy in the Mac's live DB.

## Prepare Privately

Run from the repository root. Use the existing installed package to generate a password hash interactively, avoiding plaintext password arguments:

```bash
python -m one_person_dnd.web.auth hash-password
```

Generate a random session secret locally and place it only in a private environment file. Copy `deploy/nas/env.example` to `deploy/nas/.env.nas` (ignored by Git). Set `DND_PUBLIC_ORIGIN` to the verified full external HTTPS origin, with no path. Use single-quoted values for the password hash and secret so `$` inside a hash is not interpolated by Compose. Restrict that private file to its owner; do not paste values into screenshots or logs. API keys are configured later through the protected `/models` page and remain in `/data`; the image never contains them.

For the installed UGOS project, the owner supplied a private `owner.env` referenced by the service's `env_file`. Empty password-hash/session-secret overrides were removed from `environment`, since they would override values from `env_file`. The file's contents were not inspected. This NAS configuration uses the imported image without a source build; the repository template above instead uses Compose interpolation from the private `.env.nas` file.

To check required variables without displaying expanded secrets:

```bash
docker compose --env-file deploy/nas/.env.nas -f deploy/nas/compose.yaml config --quiet
```

Build with:

```bash
docker build --platform linux/amd64 -f deploy/nas/Dockerfile \
  -t one-person-dnd:nas-0.2.0a1 .
```

Building on an ARM64 Mac targets the NAS architecture explicitly. Record the resolved base image digest, image ID and installed-package checks after building. Offline image transfer and the NAS's registry/build access remain operational choices; this candidate does not assume the NAS can download an image or has the source checkout.

## Verify Before Remote Use

1. Confirm the actual NAS Docker application/proxy entry and HTTPS origin. The official [Docker shortcut instructions](https://support.ugnas.com/detail/article/zh-CN/289) and [remote-access instructions](https://support.ugnas.com/detail/article/zh-CN/236) are references, not proof that this specific app is compatible.
2. Supply the private auth settings and inspect the expanded Compose topology without printing credentials. Launch only after the proxy connection is selected; never disable auth or secure cookies to get past an access failure.
3. Through both the NAS app and UGREENlink, verify login, protected pages, same-origin form submission, CSRF/logout and actual reviewed SSE progress/final delivery, including a failed-request retry. The current app requires a top-level root-path page, not an iframe or `/dnd` subpath. Login, POST and SSE must finish on the same fixed HTTPS origin; local/remote domain switching is not automatically compatible. Preserve the original Origin and cookies. `DND_PUBLIC_ORIGIN` supports an internal HTTP proxy hop; do not set `FORWARDED_ALLOW_IPS=*` or use forwarded headers as authentication. SSE must not be buffered, and the proxy idle/read timeout must exceed the configured turn timeout (default 180 seconds) with margin; the app currently sends no SSE heartbeat.
4. On mobile, verify story/input, drawer focus and form feedback; restart the single container and verify a synthetic save/config persists. Use a bounded explicitly authorized model request only when offline checks pass. Health status alone is insufficient.
5. Retain a private consistent backup before importing or updating real saves. Stop the writer or use SQLite's backup API, include the matching INI, and verify restoration separately. `docker compose down` keeps the volume; **do not use `down -v`** when saves are needed. Application rollback does not undo schema migrations.

For existing runtime, authentication and backup contracts, see [Local Runtime](../../docs/LOCAL_RUNTIME.md). HTTPS owner login, anonymous redirects, synthetic UI writes/reads, the checked synthetic data across one container restart and one published model turn are verified. This does not establish the full CSRF/logout security matrix, streaming timeouts, mobile webview behavior or persistence of the model configuration created after that restart.

## NAS Installation Check (2026-10-08)

- Imported `one-person-dnd:nas-0.2.0a1`; the NAS UI reported 149 MB. Created project `one-person-dnd-nas`, volume `one-person-dnd-nas-data`, bridge `one-person-dnd-nas_dnd-private` and its container, publishing `127.0.0.1:8010:8000`. No real save or API key was imported.
- Created the desktop shortcut named `独行DND` through Docker's container shortcut settings and observed its generated HTTPS origin, recorded here only as `<game-origin>`. Official [container instructions](https://support.ugnas.com/detail/article/zh-CN/289) cover custom name, icon and port; the [PC instructions](https://support.ugnas.com/detail/article/zh-CN/236) apply to firmware 1.19.0.0042 and later. This ordinary-container route does not require a developer-authorized UPK. Mobile availability still requires a device check.
- Earlier, a temporary `sleep 600` entrypoint kept the container alive solely to discover the shortcut origin. The proxy's `failed to forward request` occurred without an HTTP listener, so did not establish loopback incompatibility. After removing that override, the original entrypoint with empty credentials and `restart: no` ended in `Exited (2)`, reporting `DND_AUTH_PASSWORD_HASH: Set the private owner password hash`. This historical check verifies missing-credential refusal before listening. No temporary probe remains running.
- The owner subsequently supplied private `owner.env`. UGOS recreated the same container with `env_file`, no empty credential overrides, the original entrypoint and `restart: unless-stopped`, retaining the same named data volume. The NAS UI showed `Up 7 min (healthy)` and 44.9 MB of the 512 MB memory limit. The fixed HTTPS shortcut opened the application's `私人冒险` login page; anonymous `/game`, `/models` and `/saves` each redirected to `/auth/login?next=...` for the requested page. Those initial anonymous checks established loopback proxy connectivity and the access gate, separately from the authenticated checks below.
- The owner personally logged into the game through UGREENlink. The UI created an independent synthetic adventure `NAS 合成验收 2026-10-08`, chapter `容器重启持久化检查`, blue-stone-bridge scene marked `NAS-20261008`, and a synthetic snapshot before restarting the container. Character item `NAS 验收银钥匙` and synthetic notes were saved and remained visible after a page reload. These are authenticated UI writes/reads, not evidence of persistence across a container restart; the chapter title is a test label, not a passed result.

The earlier stopped staging state is superseded by the running configuration above. No real save or API key was imported from the Mac. The owner entered a private model key directly on the NAS; its value was not inspected. Retain the independent data volume and private auth file during subsequent verification; do not print the expanded credential environment or substitute anonymous access for a failed login.

## Browser Layout and Container Restart (2026-10-08)

- On the real NAS HTTPS entry, `/`, `/new`, `/models`, `/saves` and `/game` loaded after owner login. At browser viewport 390 x 844, document width was 390 px, the character drawer fit inside the viewport, and Escape closed it and returned focus to `展开冒险面板`. At 1280 x 720, document width was 1280 px. These are desktop-browser viewport checks against the NAS, not real-phone or mobile NAS app acceptance.
- Through UGOS UI, only the DND container was restarted. It returned to `Up 7 seconds (healthy)` with 44.4 MB of the 512 MB memory limit; `/models` correctly returned to login. After the owner re-logged in, the synthetic adventure `NAS 合成验收 2026-10-08`, chapter `容器重启持久化检查`, blue-stone-bridge marker `NAS-20261008`, snapshot `NAS 重启前合成快照`, silver-key item and notes were all checked and still present. This verifies that batch of synthetic data across one restart of the same container and named volume, not NAS reboot/reinstallation, backup restoration or the newer model configuration.

## Private Model and Observation Turn (2026-10-08)

- After re-login, the owner created a private `DeepSeek Chat` profile directly on the NAS. Its card showed it as the current DM, and the UI connection test returned `连接成功：OK`. The model key was entered by the owner, not imported from the Mac; this profile was created after the container restart and has not yet been tested across another restart.
- One ordinary visible-observation action was sent through the real NAS HTTPS UI. It published a story with three action suggestions and `世界裁判：无需检定`; the system's playability check passed, and the world-ruling/constraint diagnostics reported three model calls. A reload retained the story and frozen diagnostics. The character's silver key and notes were unchanged, with no pending state changes. This is one synthetic non-check turn, not combat, ability-check, reward or long-term gameplay acceptance.
- With that published story loaded at browser viewport 390 x 844, document width remained 390 px without horizontal page overflow. Clicking a suggestion filled and focused the action input without sending a turn; the test draft was cleared and the viewport reset afterward. This is a browser viewport check, not real-phone NAS app acceptance.
- Client waiting and the final result were observed, but the intermediate stages were not captured. Do not claim immediate stage-by-stage SSE, weak-network reconnect or long-timeout behavior from this run. Real-phone UGREEN NAS app behavior also remains for the owner to verify.

## Local Candidate Check (2026-10-07)

- Built `one-person-dnd:nas-0.2.0a1` for `linux/amd64` on the Mac's Docker Desktop. Image ID: `sha256:6033c7837b5ff411fc2f9700fadbcd0ee24d58c3f1f617a6e9cde96caa03a179`. Resolved Python base: `sha256:34386ef0cb081344d7ec1c103ba398e6e9f64e9ab3a1509accc92a4e24a07258`.
- The installed wheel ran as UID 10001 with a read-only filesystem, temporary `/data`, no external network and no published ports. Synthetic credentials passed login, Secure Cookie, `/`, `/models`, `/saves`, `/game`, static assets, cross-origin rejection, health and writable isolated database checks. This simulates the internal HTTP hop; it is not a real HTTPS or UGREEN proxy test.
- Exported archive `one-person-dnd-nas-0.2.0a1.tar` SHA-256: `de7bb9b0d9bce4425a2de792438443a17354278254d667924dbd65e0966249c6`. The image contains no user credentials or saves. Three offline candidate checks also passed.
- At this 2026-10-07 local check, nothing had yet been installed on the NAS. The later installation check above supersedes that status; these local results still do not establish durable-volume restart, remote access, certificate handling, SSE or live model connectivity.

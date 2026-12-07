# Runbook

This runbook is for local development, smoke testing, backups, and troubleshooting.

## Install

Use Python 3.12.

```bash
python -m pip install --upgrade pip
pip install -r requirements.txt
pip install -e .
```

## Run Locally

```bash
python -m one_person_dnd --no-browser
```

Open:

```text
http://127.0.0.1:8000
```

Override port:

```bash
python -m one_person_dnd --port 8010 --no-browser
```

The launcher rejects non-loopback listeners by default. To expose the app deliberately on a trusted network:

```bash
python -m one_person_dnd --host 0.0.0.0 --allow-non-loopback --no-browser
```

This exposes saves and model configuration to the network. Same-origin write checks are not authentication. Owner access protection is off by default; opt-in settings, loopback HTTP limitations, isolated preview paths and recovery instructions are in [Local Runtime](LOCAL_RUNTIME.md). Non-loopback access requires a trusted network or an explicitly configured HTTPS access boundary; this local preview does not set one up.

## NAS Candidate

The opt-in [UGREEN NAS candidate](../deploy/nas/README.md) contains an allowlisted Docker build and a Compose configuration for x86-64 NAS hardware. It requires owner authentication and a verified HTTPS origin, keeps saves in an independent local volume, and publishes only a NAS loopback port by default. Owner login, anonymous redirects, synthetic writes/reads, checked synthetic contents across one DND-container restart and one private-model observation turn passed through UGREENlink on that binding. Re-login and compare actual saved contents after restarting; healthy status alone is not persistence proof. The model profile was created after that restart, so its persistence still needs another restart check. Immediate SSE stages, reconnect/long-timeout behavior and real-phone NAS app access remain pending. Never work around an access failure by disabling authentication or trusting arbitrary forwarded headers.

For an ordinary container, Docker's desktop shortcut settings provide the UGREENlink entry without requiring a UPK; use UGREENlink ID login rather than DDNS/IP login to test that remote path. A generated HTTPS origin proves only the entry exists. `failed to forward request` while a temporary probe runs no HTTP server cannot distinguish an absent listener from loopback proxy incompatibility. Missing owner credentials must leave the original game entrypoint stopped before it listens; do not leave a probe entrypoint or restart loop in place. Current hardware checks and remaining acceptance items are maintained only in the NAS deployment guide above.

Known UI limitation from the NAS observation turn: after the first live publication, the empty first-scene placeholder and opening suggestions remained until a reload, which hid them correctly; this is a non-blocking presentation issue, not evidence that the published turn failed to persist.

## Configure LLM

Recommended path:

1. Open `/models`.
2. Review existing profile cards first. If none is suitable, expand `添加模型`.
3. Use the DeepSeek quick-start option for the common path; it submits `base_url = https://api.deepseek.com/v1` and `model = deepseek-chat`.
4. For custom OpenAI-compatible servers, open the advanced custom form, then set `base_url`, `api_key`, `model`, and timeout.
5. Click test.
6. Set the profile active.

When editing an existing profile, leave the API Key field blank to keep the stored key. The edit form should not render the saved key back into the page.

Legacy path:

1. Copy `api_config.example.ini` to `api_config.ini`.
2. Fill `[llm] base_url`, `api_key`, and `model`.
3. Start the app; `/models` will import the legacy `[llm]` config as `默认配置` if no DB profile exists.

`api_key` may be empty for local OpenAI-compatible servers. The client will omit the `Authorization` header when the key is blank.

## Smoke Test

After a code or dependency change:

```bash
python -m compileall -q src/one_person_dnd
python -m unittest discover -s tests -p "test*.py"
python -m one_person_dnd --no-browser
```

If the package is not installed in the current shell, use:

```bash
PYTHONPATH=src python -m compileall -q src/one_person_dnd
PYTHONPATH=src python -m unittest discover -s tests -p "test*.py"
```

Then check:

- Use the top-nav language control to switch to English and back to Chinese. `/`, `/models`, `/new`, `/saves`, `/memory/world`, `/threads`, `/game`, HTMX partials, and turn-stream notices should keep one language per response; the selected language persists after reload. Existing campaign, character, world, and story content must remain byte-for-byte unchanged.
- `/` loads and reports LLM configured when an active DB profile exists from `/models`, even if legacy `api_config.ini [llm]` is absent.
- `/` leads with the active campaign, current chapter, character/DM state, recent story, and last-played time; `继续故事` is primary and `新冒险` is secondary.
- `/models` lists existing profile cards before the folded creation area; DeepSeek appears first inside creation, custom OpenAI-compatible fields remain advanced, and blank edit keys preserve stored credentials without rendering them.
- Saving a new model shows a “test connection first” next step rather than claiming the provider already works.
- `/saves` lists existing adventures and chapters before folded creation forms, loads the latest 50 snapshots per chapter, and shows the total count/empty state. Restoring a snapshot must show a destructive confirmation and create an automatic safety snapshot before changing current state.
- `/memory/world` loads.
- `/game` loads with a story-first desktop layout. Empty chapters show the composer before empty history; chapters with turns show history first. The latest DM choices form a compact action deck beside the composer and only fill the textarea, while historical choices are collapsed. A meaningful exploration/social check shows ability/skill, DC, dice, modifiers, and outcome under the player action; a raw manual roll stays separate. Recalled context stays in World; critic/response diagnostics stay in System. At 1280×720, 1920×1080, and 2560×1440 there must be no horizontal page overflow, the sidebar should remain about 400px within its draggable limits, story and sidebar should scroll independently inside the remaining viewport, and the composer must remain reachable. The maximum page content width is about 2160px. The pending-review callout remains hidden at zero, Cmd/Ctrl+Enter obeys the visible send-button state, and character mutation forms keep visible polite submission feedback.
- Check 320×740, 390×844, 430×932 and 768×1024 narrow screens in both languages: no horizontal page overflow, input/send remain reachable, adventure drawer contains its own scroll, Escape closes it and returns focus. Repeat with a short viewport to simulate keyboard space. Browser emulation does not prove behavior on a physical iOS/Android keyboard.

With a working LLM profile:

- `/models` test returns a response.
- `/new` can produce an editable proposal, generate a readable preview with level/six abilities/skill proficiencies, return to the form without losing the full draft, and create a new campaign/first session without mutating the previously active save.
- `/game` can submit a turn and append a DM response; any DM choice buttons should fill the player input when clicked.
- `/character/panel` shows a readable character overview when a character sheet exists, including abilities, inventory, conditions, and notes; HP/gold quick adjustment and status/inventory/note saving should preserve existing character fields, while raw JSON remains available in the advanced section.

## Backup and Reset Local Data

Runtime data is local and ignored by Git:

```text
api_config.ini
.one_person_dnd/one_person_dnd.sqlite3
```

Backup:

Stop the app before copying the database. SQLite uses WAL mode, so copying only the main database file while it is live can omit committed data still represented by WAL files. For a live backup, use SQLite's online backup API rather than `cp`.

```bash
cp api_config.ini api_config.ini.backup
cp .one_person_dnd/one_person_dnd.sqlite3 .one_person_dnd/one_person_dnd.sqlite3.backup
```

Reset the database only:

```bash
mv .one_person_dnd/one_person_dnd.sqlite3 .one_person_dnd/one_person_dnd.sqlite3.bak
python -m one_person_dnd --no-browser
```

Reset config only:

```bash
mv api_config.ini api_config.ini.bak
cp api_config.example.ini api_config.ini
```

Do not run destructive reset commands unless the user explicitly wants to discard local saves.

## Troubleshooting

### Startup shows missing python-multipart

Install dependencies and restart:

```bash
pip install -r requirements.txt
python -m one_person_dnd --no-browser
```

### Port 8000 is already in use

Run on another port:

```bash
python -m one_person_dnd --port 8010 --no-browser
```

### LLM test fails with 404

Check `base_url`.

Accepted examples:

```text
http://localhost:8000/v1
http://localhost:8000/v1/chat/completions
```

The client appends `/chat/completions` unless the URL already ends with it.

### LLM test fails with authorization errors

Check that the API key belongs to the selected provider. For local servers with no key, leave `api_key` blank; the client will not send a bearer token.

### DeepSeek test fails

Check that the active profile uses `provider = deepseek`, `base_url = https://api.deepseek.com/v1`, a non-empty API key, and a valid model such as `deepseek-chat`.

### Streaming response appears stuck

Default Web turns use `[harness] enabled=true`. Reviewed SSE intentionally shows phase progress, not narration tokens; the final story appears only after AdherenceJudge accepts it. Inspect System diagnostics and `turn_runs` for the failed role. Retry the unchanged draft to resume that stage without rerolling. Do not reset the durable call/repair budget or publish an unreviewed draft to hide a timeout. `[harness].turn_timeout_seconds` defaults to 180 and is clamped to 30-600; active transport timeouts are inactivity bounds, not hard end-to-end cancellation.

The following token-stream note only applies with `[harness] enabled=false`:

Some OpenAI-compatible providers do not reliably send `[DONE]` or close the stream. The client treats read inactivity as end-of-stream only after receiving tokens. Increase `timeout_seconds` in the active profile if long pauses are expected.

Do not add a second non-streaming repair request to the streaming route; see `AGENTS.md`.

### DM response is not split into choices

The parser expects exact delimiter lines:

```text
===NARRATION===
===CHOICES===
===DM_NOTES===
===MEMORY===
```

Reviewed turns share one narrative repair-and-rejudge cycle across protocol, semantic and choice problems (3 calls normally, 5 with that repair). World/Judge each have one additional durable output-format recovery; Judge/recheck share their allowance, so an uninterrupted turn can reach 7 calls. All calls and persistent provider retries remain under the same total ceiling of 10 for that attempt. Only typed JSON/field-shape errors and explicitly reported truncation can trigger format recovery, not semantic disagreement, unknown source IDs or fabricated quotations. Legacy non-streaming can use one delimiter repair and one playability repair; legacy token-stream parses best-effort without a post-stream model repair.

For an explicit private official DeepSeek profile, `[harness] deepseek_judge_thinking=true` selects a separate thinking/high review client with at least 16384 output tokens, preserving larger configured values. Legacy chat/reasoner aliases map to flash; native flash/v4-pro choices are preserved, and unknown models are unchanged. World/narration keep the selected profile, the same API endpoint/key is used, and no stored profile is rewritten. Set this flag to `false` to keep all roles on the selected model/mode. Other providers and custom/router endpoints are unchanged. The reasoning token budget increases costs and waiting time; the earlier 8192-cap two-case calibration took about 12 and 17 seconds, not a measurement of the current 16384 setting. Role audit records requested/response model, aggregate usage, output length and a whitelisted finish reason, not hidden reasoning. Missing metadata in older reports means unknown.

If a semantic role returns empty or invalid output, inspect the durable call's `finish_reason` before attribution. `length` confirms provider truncation; completion_tokens equal to the cap without a finish reason only suggests it. Format recovery retries that same role against the original snapshot and frozen draft, not the whole turn. A consumed `format_recoveries` allowance survives browser retries, and exhausted recovery or call budgets stop safely without publishing. Preserve the synthetic DB and resume its original attempt for acceptance testing instead of discarding it and restarting a chapter; the chapter script's persistent workspace keeps already completed approval/snapshot steps from being repeated.

For a citation failure, compare `basis` with the saved snapshot IDs, not just authoritative IDs. A real `approval_audit` reference is allowed as low-trust context; it is not proof of current ownership and must not be relabeled confirmed. Only missing IDs remain unknown-source failures. A check still needs a confirmed current scene/world/character anchor. If a story turns a pending player-save proposal into a new NPC/organization approval task, preserve that candidate as a world-creation counterexample, not a style preference; explicit world-defined NPC procedures remain valid.

For rewards, compare the stated denomination against `STATE_DELTA`: `gold` is whole GP, so one copper/silver coin is not one gold. The shared character contract directs small change into an inventory entry with quantity and denomination, or no gold mutation. Do not fix this with a new currency schema, silently convert old balances or accept a schema-valid gold increase as proof that the reward was correct.

### DM choices are repetitive or declare outcomes

For default reviewed turns, inspect `agents/semantic.py` and the saved review evidence. The legacy `agents/response_evaluator.py` keyword rules do not veto reviewed output. Offered choices are not executed actions: a multi-action suggestion alone is not a player-agency violation. Reviewed POST/SSE share their one repair budget; legacy token-stream only reports warnings. Preserve the actual prompt/output counterexample when calibrating a judge, rather than adding keyword blockers. Terminal review errors show bounded reasons immediately; unchanged retries retain the same rejection, while editing action/context starts a new attempt.

### An ability check changes after retry or creates a duplicate turn

Inspect the whole attempt chain before looking at the LLM:

1. The browser form must send a stable `attempt_id`; editing action text, tags, or turn context intentionally creates a new id.
2. Reviewed turns must checkpoint WorldArbiter's ruling and commit `adjudication_records` before Narrator. Legacy `prepare_turn()` freezes before its sole DM role.
3. The first raw turn write must store the same `attempt_id` and `adjudication_json`, then bind the ledger row to that turn in the same transaction.
4. A completed retry must emit the stored final turn without a new LLM call. An incomplete provider retry must reuse the stored record and dice.

Do not fix this with a deterministic RNG seed or by rerolling after a timeout. Replay comes from the stored record. If `AttemptConflict` appears, the same id was reused with changed text/tags/context and must fail closed.

### A check does not use the expected character modifier

Inspect `character_sheets.json_text` through the character panel's advanced view. Rules-ready sheets use `level`, six `abilities`/`ability_scores` keys (`STR`, `DEX`, `CON`, `INT`, `WIS`, `CHA`), and `skill_proficiencies`. Missing legacy scores temporarily use 10 and show a warning; malformed scores or an invalid level needed for proficiency produce `needs_input` without rolling. Manual dice remain separate from semantic canonical checks. Attacks/initiative/damage belong to the confirmed `combat/` engine, not this ability-check module; full 5E and saving throws remain unsupported.

### Combat waits for confirmation

Open Character's combat panel, confirm editable player/enemy/weapon statistics, then approve the start proposal. Attack/dodge/disengage/retreat/heal buttons fill the normal action input. Each frozen round is a pending combat proposal; apply or reject it before another round. Rest requires explicit safe-location and elapsed-hours input. If a character edit makes a pending round stale, do not overwrite it with old HP: reject it and start from current state. Snapshot restore discards future encounters and preserves only confirmed state, not an unapproved result.

For exploration-only play, choose the configuration form's player-only save command. It neither creates an opponent nor rolls initiative; growth and rest become available without staging a battle. Use the separate rest form to confirm safety and hours. Rest first creates a pending preview, and only approval updates HP/Hit Dice and the rest clock. Natural-language requests cannot silently assert a safe long rest.

### State changes do not apply automatically

Advancement is a separate player-selected milestone action in Character: choose a confirmed closed thread, inspect the level/max-HP/Hit-Die preview, and approve it once. Current HP does not refill. Confirm the character's Constitution and Hit Die configuration first; resolve pending character/combat changes and finish active combat. If the thread or character changed after preparation, reject the stale request and prepare it again. Repeated claims are blocked by the character's milestone ledger, which is rewound with snapshots; this is not an XP/class-feature automation system.

This is expected. DM `===STATE_DELTA===` creates a pending request. The player applies or rejects it from the character panel. The panel uses `domain.state_changes.preview_state_delta()` to show HP/gold/inventory-style previews where possible, then `/character/change/apply` uses `guardrails.validate_state_delta_json()` and `domain.state_changes.merge_state_delta()` before writing the character sheet.

Already applied or rejected request IDs are no-ops, including ordinary character and thread proposals. Replaying an old approval cannot restore a consumed item or create the same thread again. If a saved item differs from a report's expected label, inspect the actual delta and narrative before treating a strict string assertion as a gameplay failure.

Malformed `STATE_DELTA` or `THREAD_UPDATES` JSON should not create a pending request. Both paths suppress those optional sections while keeping the published raw output and audit. Do not automatically rewrite malformed optional JSON or block an otherwise semantically accepted story solely for it. This is distinct from granting an item in narration without player intent, which the semantic judge should request to repair. Legacy token-stream still must not make a post-stream LLM repair call.

Schema v12 adds `turn_logs.review_guard_json`. `ProposalGuardAgent` also suppresses well-formed but invalid proposals (numeric/state scope errors and unknown/session-mismatched threads), and ignores empty proposals. Inspect System diagnostics and the saved guard audit. History/replay must retain the original suppression decision after refresh or snapshot restore; do not recheck old output using current character state. Valid proposals still require player approval. World facts in prose and reward balance are not guaranteed by these structural checks.

Schema v13 adds durable `turn_runs` and `turn_logs.semantic_audit_json`; v14 adds `combat_encounters`; v15 adds `state_change_requests.context_active`. On narrative restore, future applied/rejected audit remains stored but inactive, and cannot reenter context even if a new branch reuses a turn index. Inspect `context_active` and snapshot `proposal_context_ids` for apparent future-item contamination.

Old state-only snapshots (`narrative_json IS NULL`) preserve historical story text but clear future turn checkpoints, pending requests and encounters. This prevents a frozen future combat result from overwriting the restored character. Their historical story is deliberately not a full narrative rewind.

The character panel and turn prompt share the same parser: `domain.characters.summarize_character_sheet()`. If HP/gold/inventory/conditions/notes appear wrong, inspect the active session's `character_sheets.json_text` and make sure the first `party` entry or top-level legacy fields contain those values.

`/character/quick_adjust` and `/character/quick_state` should preserve top-level legacy sheets. `quick_state` should write player-entered items to `inventory`; if an item only appears under `notes`, inspect the status/inventory form and `web/routes/character.py`. If a legacy sheet unexpectedly gains a new `party[0]` that shadows top-level fields, check the primary-character selection helper in `web/routes/character.py`.

If an approved partial party delta unexpectedly removes fields, check that the apply path still calls `merge_state_delta()` rather than a route-local deep merge or a plain list replacement.

### Prompt context appears duplicated

Check `src/one_person_dnd/context/builder.py` first. Web turn routes should pass only the optional per-turn extra context field and enabled cheat directive into `TurnPipeline`; current scene, session state, pinned world notes, character sheet summary, dice, and action assessment are owned by ContextPack assembly.

`engine.run_turn()` remains a legacy wrapper over `TurnPipeline.run_non_streaming()` without semantic configuration. New integrations should construct `TurnPipeline` with `HarnessConfig` explicitly; Web routes use `load_harness_config()`. Both reuse ContextPack rather than route-local prompt assembly. Do not mistake legacy test coverage for reviewed-runtime coverage.

### Recalled context is missing from the game page

Check the full path instead of only `recalled_world`: `context.builder._build_recalled_context()` should populate `ContextPack.recalled_context`; `TurnPipeline.prepare_turn()` should retain it (`prepare_messages()` is only a compatibility projection); `TurnPipeline.persist_dm_output()` and `TurnResult` should keep it; `web/routes/game.py` should send it as `recalled_context` in both non-streaming template context and streaming final JSON. The server partial and inline streaming renderer should both render the “本回合参考” block.

### Recalled context is shown as skipped

This means the block was recalled but not injected into the prompt because `[memory].context_chars_for_prompt` was exhausted. Check `api_config.ini [memory]` first, then `context.builder._apply_context_budget()`. Character state, scene state, dice, action assessment, cheat directives, and pinned world notes should win over low-priority `story_memory`; if the UI shows important core context as “已裁剪”, re-check block priorities and the core-block predicate.

### Thread updates stay player-approved

This is expected. DM `===THREAD_UPDATES===` is persisted as a pending request. The character/adventure review panel shows a readable preview and lets the player apply or reject it. Applying uses `domain.thread_updates.apply_thread_updates_json()` and updates `plot_threads`; malformed JSON or unsupported status values are rejected with an error on the request.

## CI Parity

### Optional Private DeepSeek Playtest

```bash
PYTHONPATH=src python scripts/playtest_deepseek.py --preflight
PYTHONPATH=src python scripts/playtest_deepseek.py --scenario all --output /tmp/deepseek-playtest.json
```

Preflight makes no model call. The second command uses a private official `api.deepseek.com` profile and incurs model usage; never run it implicitly as part of CI. The script rejects router endpoints, reads existing credentials without changing active configuration, and uses synthetic adventures in a temporary database. It checks six bounded mechanics scenarios and a three-turn acquire/approve/reuse inventory flow. Reports contain synthetic content and usage counts, never keys or real saved stories. See [the measured results and limitations](research/2026-10-04-deepseek-playtest.md).

### Unit Suite

GitHub Actions runs:

```bash
python -m compileall -q src/one_person_dnd
python -m unittest discover -s tests -p "test*.py"
```

Keep local verification aligned with these commands unless the workflow changes.

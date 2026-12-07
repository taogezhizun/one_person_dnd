# Architecture

`one_person_dnd` 是一个本地优先的单人 TRPG Web 应用。浏览器负责交互，FastAPI 负责页面和表单路由，SQLite 保存长期状态，DeepSeek 或 OpenAI-compatible LLM 负责 DM 叙事。

本文描述当前运行时。Web 回合默认使用世界裁判、叙事者、遵循裁判三个独立 LLM 请求；
职责与证据边界见 [MULTI_AGENT_DESIGN.md](MULTI_AGENT_DESIGN.md)。代码接入不等于真实连续游玩已验收。
隔离副本、可选本地访问保护与备份/打包见 [LOCAL_RUNTIME.md](LOCAL_RUNTIME.md)。本轮只交付本地预览，不包含托管服务。

绿联 NAS 的候选运行包装位于 [deploy/nas](../deploy/nas/README.md)：Python wheel 面向非 root 单进程容器，独立 NAS 数据卷挂载到 `/data`，不改变业务模块。普通容器桌面快捷方式提供 UGREENlink 入口，无需以 UPK 为前置；固定 HTTPS 经 NAS loopback 发布端口已验证登录、匿名门禁、一批合成数据跨单容器重启保留及一次私人 DeepSeek 非检定回合发布。阶段 SSE/重连、重启后新建模型配置的持久化、真实移动客户端与长期玩法仍待验收。

## 模块图

```text
Browser
  |
FastAPI app: src/one_person_dnd/web/app.py
  |
Localization: src/one_person_dnd/web/localization/
  |-- request-scoped zh-CN/en catalog, cookie binding, Jinja/JS adapters
  |
Routes: src/one_person_dnd/web/routes/
  |-- locale.py         interface language cookie and safe redirect
  |-- saves.py          campaigns, sessions, snapshots, fork/restore
  |-- models.py         LLM profiles and active model selection
  |-- setup.py          legacy api_config.ini LLM setup
  |-- game.py           game page, turn submission, SSE stream, dice, session state
  |-- memory.py         WorldBible and StoryJournal pages
  |-- threads.py        PlotThreads tracker
  |-- character.py      character sheet, pending state changes, quick adjust
  |-- combat.py         confirmed encounter setup, rest, end and panel
  |-- cheats.py         session-scoped cheat directive
  |-- new_adventure.py  LLM-generated starter world and character sheet
  |
Web presentation: src/one_person_dnd/web/turn_presenter.py
  |-- canonical history/non-streaming/streaming turn dictionaries
  |
Domain: src/one_person_dnd/domain/
  |-- actions.py        PlayerAction and ActionAssessment
  |-- characters.py     CharacterSummary and prompt-readable sheet summary
  |
Adjudication: src/one_person_dnd/adjudication/
  |-- core.py           replayable SRD 5.2.1-style ability checks and attempt ledger adapter
Combat: src/one_person_dnd/combat/
  |-- __init__.py       bounded solo combat rules, d20-backed frozen rolls
  |-- service.py        encounter proposals and transactional approval/rejection
Advancement: src/one_person_dnd/advancement/
  |-- __init__.py       frozen milestone proposal and level-derived proficiency
  |-- service.py        player-selected milestone, atomic character/combat approval
  |
Context: src/one_person_dnd/context/
  |-- pack.py           ContextBlock and ContextPack
  |-- selection.py      World/story/thread/recent-turn selection
  |-- builder.py        Builds ContextPack for a player action
  |-- facts.py          versioned authoritative snapshot and source-status separation
  |
Agents: src/one_person_dnd/agents/
  |-- action_judge.py        deterministic action classification and dice detection
  |-- context_curator.py     ContextPack assembly agent
  |-- dungeon_master.py      prompt message builder and LLM call wrapper
  |-- continuity_critic.py   delimiter/protocol warnings
  |-- response_evaluator.py  next-action choice quality warnings
  |-- proposal_guard.py      deterministic character/thread scope checks and frozen review audit
  |-- state_keeper.py        persistence wrapper
  |-- pipeline.py            shared TurnPipeline for non-streaming and streaming setup
  |-- semantic.py            WorldArbiter, Narrator and AdherenceJudge LLM roles
  |-- reviewed_turn.py       checkpointed, bounded review-before-publication runtime
  |
Engine: src/one_person_dnd/engine/
  |-- prompt_builder.py builds DM system/context messages
  |-- orchestrator.py   protocol repair, persistence, rollups, and legacy run_turn wrapper
  |-- parser.py         parses DM delimiter protocol
  |-- dice.py           parses and rolls NdM expressions
  |-- guardrails.py     validates state delta JSON
  |
LLM: src/one_person_dnd/llm/
  |-- client.py         OpenAI-compatible chat and SSE transport
  |-- providers.py      provider presets; DeepSeek reuses OpenAI-compatible transport
  |
Persistence: src/one_person_dnd/db/
  |-- schema.py         SQLite schema and migrations
  |-- repos/            SQL access helpers
```

## Startup

`python -m one_person_dnd` enters `src/one_person_dnd/__main__.py`, then `launcher.main()`.

Startup sequence:

1. Parse optional `--host`, `--port`, `--no-browser`, and `--allow-non-loopback` overrides.
2. Resolve paths through `paths.ensure_app_dirs()`; `DND_DATA_DIR` and `DND_CONFIG_PATH` can select independent local data/config directories.
3. Read `[server]` from `api_config.ini`, with defaults if missing.
4. Reject a non-loopback effective host unless `--allow-non-loopback` was explicitly supplied.
5. Create the FastAPI app via `web.app.create_app()`; validate optional owner-auth configuration before DB initialization.
6. Initialize SQLite with `db.init_db()`.
7. Include all routers, install request-scoped localization and central unsafe-write protection middleware, and mount `/static`.
8. Optionally open the browser and run Uvicorn.

If `python-multipart` is missing, `create_app()` returns a minimal page explaining the missing dependency instead of crashing during route registration.

## Interface Localization

`web.localization.LocaleMiddleware` resolves one immutable `Localizer` for the complete HTTP response lifetime, including HTMX partials and SSE streams. The current page locale header wins over the `opd_locale` cookie so a second browser tab cannot change the language of an in-flight partial; invalid or missing values fall back to `zh-CN`. Jinja receives `t()`, locale metadata, localized diagnostic maps, and the browser catalog through a context processor. Browser-only text uses the same catalog through `window.DndI18n.t()`.

Catalog entries use stable semantic keys and store the Chinese/English pair together. Startup validation rejects mismatched interpolation placeholders. Locale never enters `TurnPresenter`, the adjudication fingerprint, SQLite, player input, or AI narration: those values are presented exactly as stored. Prompt-only structural prefixes in `ContextPack.recalled_context` carry separate locale-neutral `preview_data`; `web.recalled_context_presenter` projects scene, character, world, plot, story-memory, and adjudication metadata for the current response without rewriting the prompt preview. `POST /locale` accepts only supported locales, validates the local redirect target, writes an HttpOnly `SameSite=Lax` cookie, and reloads the whole page to prevent mixed-language DOM state.

## Runtime Files

- `api_config.ini`: local config for server, legacy LLM settings, active campaign/session, and memory knobs.
- `.one_person_dnd/one_person_dnd.sqlite3`: local SQLite database.
- `api_config.example.ini`: tracked example config.

Local defaults keep runtime files under the repository root. Explicit path overrides isolate previews and recovery copies without modifying the default save. CLI `--port` wins over `PORT`, then INI/default. Optional owner authentication is off unless `DND_AUTH_REQUIRED=1`; it validates required secrets before DB initialization. Each data directory supports one application process/worker, not concurrent instances sharing active config and in-memory sessions.

## Data Model

Schema version is `15` in `src/one_person_dnd/db/schema.py`.

| Table | Purpose |
| --- | --- |
| `campaigns` | Top-level campaign/save container. |
| `sessions` | Play sessions under a campaign, including scene, status, parent session, and sidebar state. |
| `world_bible_entries` | Campaign-scoped world facts: locations, NPCs, organizations, rules. |
| `story_journal_entries` | Session-scoped memory suggestions from DM output. |
| `turn_logs` | Player input, raw DM output, dice events, turn index, optional `attempt_id`, frozen adjudication JSON, and `review_guard_json` containing the proposal warnings/suppressed sections copied into narrative snapshots. |
| `adjudication_records` | Pre-LLM immutable adjudication ledger, unique by `(session_id, attempt_id)`, with an expiring generation claim and a link to the completed turn after raw persistence. |
| `turn_runs` | Schema v13: frozen fact snapshot, durable role outputs/call budget, session generation lease and published-turn link. `turn_logs.semantic_audit_json` preserves the final semantic audit. |
| `combat_encounters` | Schema v14: session-scoped solo encounter state; pending transitions retain their confirmed before-state until approval. |
| `plot_threads` | Open/closed quest or plot threads for continuity. |
| `session_summaries` | Deterministic chapter and campaign rollups from story journal entries. |
| `character_sheets` | Authoritative JSON character/party state per session; parsed into a prompt-readable `CharacterSummary`. |
| `state_change_requests` | Character/thread/combat/rest/advancement proposals for player approval. Schema v15 `context_active` archives future approval audit after snapshot rewind without deleting it. |
| `llm_profiles` | Saved model configurations. |
| `app_settings` | Small key/value settings, including active LLM profile id. |
| `session_snapshots` | Manual snapshots used for restore and fork. `narrative_json` captures the session's entire `turn_logs`/`story_journal_entries`/`plot_threads`/`session_summaries` set at snapshot time (nullable; `NULL` for snapshots taken before this column existed). |
| `session_cheats` | Session-scoped cheat directive injected into prompt. |
| `manual_change_logs` | Audit log for player/manual state operations. |

## LLM Profile Resolution

`load_active_llm_config()` prefers DB profiles:

1. If no DB profile exists and `api_config.ini [llm]` is configured, import it as `默认配置`.
2. Read `app_settings.active_llm_profile_id`.
3. Return that DB profile as an `LLMConfig`.
4. Fall back to `api_config.ini [llm]`.

`/models` is the preferred setup path. It lists existing profiles first, then exposes model creation through progressive disclosure. Inside the creation area, DeepSeek remains the quick-start option before the generic provider form:

- `deepseek`: quick-start form submits `provider = deepseek`, `base_url = https://api.deepseek.com/v1`, `model = deepseek-chat`, and a non-empty API key.
- `openai_compat`: custom OpenAI-compatible endpoint in the advanced configuration form.

The home page and game routes use the same active-profile resolution path, so a DB profile created through `/models` is treated as configured even when legacy `api_config.ini [llm]` is absent. Existing profiles can be edited without exposing their saved API key: a blank key field means "keep the stored key".

The `/models` profile list uses readable cards so active state and primary actions can be scanned before technical fields. Provider, endpoint, model, timeout, and credentials stay in advanced details where possible. API keys use password fields with `autocomplete="new-password"`; templates never render a stored key back into the page. Legacy `/setup` requests redirect to `/models` instead of maintaining a second configuration surface.

The client accepts both `base_url = http://host/v1` and `base_url = http://host/v1/chat/completions`.

## Turn Flow

Game turns are handled by `src/one_person_dnd/web/routes/game.py` and `agents.pipeline.TurnPipeline`. Web routes load `[harness] enabled=true` by default and enter `ReviewedTurnRunner` for both ordinary POST and SSE. Programmatic callers without `HarnessConfig`, including the legacy `engine.run_turn()` wrapper, retain the legacy path described below.

### Reviewed Runtime (Default Web Path)

`context.facts` captures current scene, canonical character state, WorldBible, threads, combat and separately labeled narrative/proposal evidence. WorldArbiter sees the snapshot and player intent, but no future dice. Its semantic `AdjudicationPlan` selects automatic/check/impossible/clarification/unsupported; only `ActionAdjudicator` computes and freezes the ability-check numbers. Explicit manual expressions remain separate evidence and cannot cancel a semantic check or add its modifier twice.

The Narrator receives the ruling and frozen result. AdherenceJudge independently checks the actual draft against those sources. Semantic, protocol and choice issues share one narrative repair-and-rejudge cycle: normally 3 model requests, plus 2 for that repair. WorldArbiter and AdherenceJudge can each spend one additional output-format recovery; Judge/recheck share the same durable allowance. Thus an uninterrupted turn can reach 7 requests, while all failures and technical retries remain under the durable ceiling of 10. Recovery only handles typed JSON/field-shape errors or an explicit provider `finish_reason=length`, not unknown source IDs, fabricated quotations, privileged fields or a semantic revise decision. It reuses the original facts and saved ruling/draft/mechanics, never rerolls or regenerates accepted phases. `[harness].turn_timeout_seconds` defaults to 180 (30-600); deadlines are checked between requests and bound transport inactivity timeouts, not hard wall-clock cancellation of an active HTTP call.

`[harness].deepseek_judge_thinking=true` lets the transport create a separate thinking review client only for an explicit DeepSeek provider at the exact official HTTPS API endpoint. AdherenceJudge and its recheck use explicit thinking/high effort and at least 16384 output tokens, preserving larger configured values. Legacy `deepseek-chat`/`deepseek-reasoner` aliases map to flash; native flash/v4-pro choices are preserved, and unknown models are unchanged. WorldArbiter and Narrator keep the selected profile. This does not modify stored profiles or route other providers/custom endpoints. Disabling the switch restores one selected client for all roles. All calls consume the same durable budget/deadline and log requested/response model, usage, output length and whitelisted finish_reason, never `reasoning_content`. Empty/null content retains safe transport metadata; older missing finish reasons remain unknown. Thinking improves the tested conditional-permission counterexample but adds latency/tokens; the increased output cap is not a guarantee of correct judgment or complete output.

`turn_runs` checkpoints each stage and grants one generation lease per session. Changed character/world/scene facts invalidate publication. Publication atomically writes the accepted turn, guard/semantic audit, memory, pending proposals, combat transition and completed attempt link. An enrichment failure rolls all publication writes back; the reviewed draft remains recoverable without rerolling. Completed attempts replay without model calls.

Semantic `basis` citations admit all validated snapshot source IDs without changing their trust status. Historical approval audits can explain causality but cannot replace current character resources. A mechanical check additionally requires at least one confirmed/applied current scene, world or character anchor. Unknown IDs and fabricated evidence remain hard failures. `pending/applied/rejected` are player-controlled state-save markers, not fictional NPC/organization procedures; a separate world review requirement is only legitimate when explicit authoritative world rules establish it. The same distinction reaches World/Judge and the Narrator's final output contract.

Reviewed SSE sends stage progress followed by the approved final result, never unreviewed narration tokens. Judge failure does not silently fall back to unchecked DM output. System diagnostics show the incomplete stage and safe reasons. Malformed optional state/thread JSON is suppressed without automatic rewriting; a semantically accepted story can still publish without that optional proposal. Semantic contradictions in prose still require review/repair.

Reviewed turns do not invoke the legacy `ResponseEvaluatorAgent` keyword rules or critic outcome-word matching. Choice meaning, frozen-outcome adherence and agency belong to AdherenceJudge. Structural repair remains limited to missing required sections/empty narration, guarded proposals and competing combat deltas. Diagnostics are frozen in `semantic_audit.diagnostics` and reused by history/replay. A terminal semantic rejection carries bounded review reasons directly to both POST and SSE error UI, without exposing provider exceptions; an unchanged retry retains that decision, and changed intent/context creates a new attempt.

The snapshot's `proposals` collection contains only currently pending requests. Applied/rejected rows remain separately labeled approval audit; current authoritative character state wins over historical pending language. AdherenceJudge receives parsed candidate sections explicitly marked as proposed, not applied: an inventory replacement array is the canonical pending patch shape, not evidence that the model already wrote the DB.

### Legacy Compatibility Path

```mermaid
flowchart TD
  A["PlayerAction + attempt_id"] --> B["ActionAdjudicator.adjudicate"]
  B --> C["Commit frozen adjudication record"]
  C --> D{"Completed attempt?"}
  D -->|Yes| K["Replay stored turn"]
  D -->|No| L{"Claim generation lease"}
  L -->|Held by peer| D
  L -->|Acquired| E["ContextCuratorAgent / ContextPack"]
  E --> F["DungeonMasterAgent"]
  F --> G["DeepSeek/OpenAI-compatible chat completion"]
  G --> H["ContinuityCritic + ResponseEvaluator + ProposalGuard"]
  H --> I["StateKeeperAgent"]
  I --> J["turn_logs + ledger link + story/pending changes"]
  J --> K["Render final UI update"]
```

Prompt context combines:

- WorldBible blocks selected by campaign and optional tags.
- Open PlotThreads for the active session.
- Recent StoryJournal entries plus deterministic chapter/campaign rollups.
- Current scene, session title, pinned world notes, authoritative character sheet summary, session state, cheat directive, dice results, action assessment, and optional turn context.
- Recent player/assistant turns, controlled by `[memory].history_turns_for_prompt`.

Both `POST /game/turn` and `POST /game/turn/stream` enter `TurnPipeline.prepare_turn()`. It gives a missing legacy caller a server attempt id, calls the single public `ActionAdjudicator.adjudicate()` interface, and commits the immutable record before context assembly or any LLM request. A matching completed attempt returns its stored turn without calling the LLM; an incomplete retry reuses the same ability/DC/dice/result. Before prompt construction, `prepare_turn()` atomically claims the unfinished attempt; a concurrent duplicate waits for completion and replays, or returns a typed busy outcome after the bounded wait without reaching the LLM. The production client exposes its configured request timeout, and the lease is sized to cover transport retries plus the protocol-repair call instead of using a fixed duration shorter than a valid generation. Claims still expire after a crash, can be renewed during a long SSE stream, and are explicitly released after generation failure. SQLite lock/busy failures at ledger and claim boundaries become typed `AdjudicationStoreBusy` outcomes before another LLM call. `prepare_messages()` remains only a compatibility projection. Non-streaming can do one delimiter repair and then one playability repair; streaming keeps its SSE no-second-repair invariant and hands final text to `persist_dm_output()`. Raw turn insertion and ledger completion are committed together and clear the claim, so `(session_id, attempt_id)` cannot produce a second turn.

`web.turn_presenter.TurnPresenter` is the Web presentation boundary after persistence. It converts stored history and fresh `TurnResult` values into the same canonical turn dictionary, including parsed DM sections, dice events, action assessment, critic/response warnings, and pending-review state. `game.py` passes that shape to the server partial or SSE final event instead of maintaining three serializers. DOM rendering is still split between Jinja history/partials and the browser streaming renderer; replacing the latter with a server-generated canonical final partial is a future simplification, not a second turn pipeline.

Before prompt construction, `ContextPack` applies `[memory].context_chars_for_prompt` as a soft character budget over candidate blocks. Frozen adjudication, canonical character state, current session scene/state and pinned world constraints are mandatory even when they exceed that soft budget. Lower-priority story memory is trimmed first. The character block includes a canonical party/legacy proposal-path example and complete inventory replacement semantics, so ordinary rewards do not depend on the model guessing the saved schema. Prompt builders only read retained `ContextPack.blocks`.

`describe_character_delta_contract()` also defines currency units for all three roles: `gold` counts whole Gold Pieces (GP), not arbitrary coins. Copper/silver change cannot increment it one-for-one; the current subset preserves small-denomination coins as quantity/unit-bearing inventory items or omits a gold proposal. It does not add a fractional currency schema, automate exchange or reinterpret existing saved balances. Structural validation cannot by itself prove that a narrative reward and proposed currency units agree.

`ContextPack` also produces `recalled_context`, a player-readable explanation list derived from retained and skipped context blocks. Each item carries `kind`, `title`, `source`, `status`, `reason`, and a short `preview`: `included` items entered the prompt, while `skipped` items were recalled but trimmed by the budget. `TurnResult` carries this list through both non-streaming and streaming paths, and the game page renders it as “本回合参考” so players and future agents can inspect why world, character, story, thread, dice, or action-assessment context was included or trimmed.

`ActionAdjudicator` is the deep ability-check module: canonical scores, skill proficiency, level-derived PB, pre-roll DC, trusted advantage/disadvantage and total-versus-DC outcome. Natural 1/20 do not override ability-check arithmetic. Legacy text classification keeps explicit dice as raw manual rolls; a semantic plan can separately request a canonical check. Attacks and saves are not ability checks. `ActionJudgeAgent` remains a compatibility classifier; both paths project a frozen record into `ActionAssessment`.

### Solo Combat

`combat.CombatEngine` handles confirmed player/enemy configuration, initiative, melee/ranged attacks, hit/damage/critical dice, range disadvantage, ammunition, dodge, disengage, retreat/opportunity attacks, healing potions and short/long rest. It uses the existing `d20` dice library; no LLM supplies the numerical result. The player confirms editable encounter statistics before play. During an active encounter, WorldArbiter maps intent to existing target/weapon IDs; Narrator and Judge receive the frozen transition. Combat owns its character delta, so Narrator cannot add a competing HP/inventory change to the same round.

`combat.service` publishes one pending transition, and `/character/change/apply` or `/reject` updates encounter and character state together. Further combat waits for that decision. UI action buttons fill the normal composer; setup/rest/end are explicit player controls. This is a bounded solo rules subset, not complete 5E: spellcasting, arbitrary conditions, multi-PC tactical automation and death-saving throws are not implemented. Zero HP is a solo defeat state.

`POST /combat/configure` can confirm the player configuration without an enemy, encounter or initiative roll. It preserves unrelated character fields and blocks active/pending state transitions. Configured exploration-only characters can use the rest form directly: `CharacterRestTransition` freezes HP/Hit Dice changes with explicit safe-location and elapsed-time confirmation, then awaits player approval. The rest clock lives in primary character `rest` and follows snapshots; a completed encounter is updated only when one already exists. WorldArbiter directs resource-restoration requests to this form instead of inventing safety/time inputs.

### Milestone Advancement

`advancement.service` lets the player select one confirmed closed plot thread as a milestone, then prepare and approve a frozen advancement request. This is a project milestone policy, not an XP award algorithm or complete class progression. It increases level and maximum Hit Point Dice by one, and maximum HP by the SRD fixed value for the confirmed Hit Die plus Constitution modifier (minimum one). Current HP, ammunition, potions and manually configured weapon bonuses do not change. Ability checks use the new level-derived proficiency bonus.

The proposal freezes character/thread fingerprints and any completed encounter. Approval atomically updates the character, milestone ledger and completed encounter player, while active combat or pending character changes block stale growth. The claimed identity includes session, thread ID and creation time; the ledger resides in the primary character's `advancement` field and follows snapshot restore. Level 20 has no further upgrade action. Model-authored `STATE_DELTA` cannot mutate `level`, `combat`, `advancement` or `rest`; explicit player controls remain the owners.

The browser persists the attempt id with the unsent action. Retrying unchanged input keeps that id; editing action text, tags, or extra context clears it; success clears it. Historical rendering reads `turn_logs.adjudication_json` and never reruns the roller. New-adventure character generation normalizes level, all six canonical scores, and skill proficiencies so new saves are rules-ready; legacy missing scores temporarily default to 10 with a visible warning, while invalid scores fail closed as `needs_input`.

In the legacy path, `ContinuityCriticAgent` checks missing delimiters, empty narration, choice count, malformed `STATE_DELTA`/`THREAD_UPDATES`, and explicit narration that contradicts a frozen check outcome (or declares a result while rules data is unresolved). Legacy non-streaming uses the one allowed repair call with the immutable check repeated in the repair prompt. Both paths suppress malformed structured updates before creating pending review requests while retaining raw DM text; legacy streaming reports warnings but never adds a second LLM call.

Legacy `ResponseEvaluatorAgent` checks the DM's offered next actions after parsing. It warns when choices are duplicated, too generic to act on, or phrase outcomes that should remain under player/DM adjudication, such as successful persuasion or immediate NPC compliance. In legacy non-streaming turns these warnings can trigger the single playability repair prompt together with critic warnings. In legacy streaming turns they are reported but never cause a second LLM call. Remaining warnings are carried through `TurnResult.response_warnings` and rendered in the System tab's turn diagnostics rather than interrupting narration.

`ProposalGuardAgent` checks structured state/thread candidates against authoritative character and session data. It suppresses invalid numeric values, identity/scope violations and unknown/cross-session thread references before StateKeeper writes pending requests. Empty proposals create no review work. The legacy path shares its playability repair budget and never repairs after token streaming; reviewed runtime uses its own single shared repair budget. `turn_logs.review_guard_json` freezes warnings/suppression alongside raw output. History, attempt replay and snapshot restore use that audit instead of reevaluating old proposals against a later character state. These deterministic guards supplement, not replace, the reviewed path's semantic LLM roles; neither makes arbitrary lore or reward balance a mathematical guarantee.

The Web route only supplies `PlayerAction`, manual tags, the optional per-turn extra context field, and the enabled cheat directive. Session title, current scene, sidebar state, pinned world notes, character sheet summary, dice, and action assessment are read through `ContextPack` so the same block is not injected twice.

Character sheets are still stored as JSON for flexibility, but `domain.characters.summarize_character_sheet()` is the single parser used by both the prompt context and `/character/panel`. The player sees a readable role/HP/gold/inventory/abilities/conditions/notes overview first, while raw JSON editing is treated as an advanced control. `/character/quick_adjust` updates HP/gold, and `/character/quick_state` updates conditions, inventory, and notes so player-entered items become structured character items rather than only free-text remarks. Both preserve legacy top-level character sheets instead of creating a competing `party[0]`; party sheets still use the first party member as the primary character. Pending `STATE_DELTA` requests are previewed through `domain.state_changes.preview_state_delta()` and applied with `merge_state_delta()`, which recursively merges dictionaries and merges party list members by index so partial deltas do not erase existing character fields.

Pending `THREAD_UPDATES` requests are previewed through `domain.thread_updates.preview_thread_updates_json()` and applied through `apply_thread_updates_json()` only after player approval. The accepted JSON shape is `{"updates":[...]}`. Items with `id` update existing `plot_threads`; items without `id` create new open or closed threads using `title`, `priority`, `summary`, `next_step`, `tags`, and optional `status`.

DM choices are rendered as `data-choice-action` buttons in both server-rendered history and the streaming final-turn renderer. The latest turn's choices are also promoted into a compact tray next to the player input; historical choices remain collapsed under their turns. Clicking only fills and focuses the input, so the player remains in control of editing and submission. System dice events, action assessment chips, critic warnings, and response warnings must stay consistent between the server-rendered partial and inline streaming renderer, while critic/response warnings render in the System tab.

The main game UI is play-first. Home leads with the current adventure and keeps `/new` easy to reach. Empty sessions prioritize action; sessions with turns prioritize story. Desktop uses two columns, a maximum width of about 2160px, and a roughly 400px resizable adventure panel. Story and panel scroll independently; layout preferences are stored per session. Narrow screens use a single story/composer view and a modal adventure drawer, with safe-area padding, visual viewport sizing, focus containment, Escape dismissal and focus restoration. Validation covers desktop 1280×720 through 2560×1440, 320px through 430px phones, 768px tablets and short viewports. The latest choices fill the composer without submitting; history choices remain collapsed. Empty pending queues have no callout. Missing WorldBible/pinned notes trigger a lightweight setup reminder that can be skipped per session. Character, World, Threads and System tabs retain their respective summaries, lore, open threads and diagnostics. Local Lucide icons and one generated opening scene provide visual assets without remote runtime dependencies. A third persistent column and light theme are outside this iteration.

SQLite connections enable foreign keys, WAL, `synchronous = NORMAL`, and a 5-second busy timeout in `db/conn.py`. The timeout does not replace short transactions. The base template configures same-origin HTMX and disables response scripts/expression evaluation. `UnsafeWriteProtectionMiddleware` rejects cross-site or mismatched-Origin writes; headerless local clients remain compatible only without owner auth. Optional `web.auth` protects pages/API/SSE with signed owner sessions, a server-side revocation store and login throttling; authenticated writes require Origin and login/logout require CSRF. Secure cookies are the default; an explicit insecure mode is restricted to loopback HTTP. Only `/auth/login` and `/healthz` are anonymous when protection is enabled. The launcher's non-loopback flag is risk acknowledgement, never authentication; see [LOCAL_RUNTIME.md](LOCAL_RUNTIME.md).

`/new` has two model-assisted stages. `POST /new/propose` turns a free-form brief into an editable adventure name, first chapter title, premise, and preferences. `POST /new/generate` produces the readable world and character preview. Neither stage mutates the active save. `POST /new/apply` creates a new campaign and first session in one transaction, writes the approved WorldBible entries and character sheet into that new scope, and then selects it. The previously active campaign/session remains intact.

Snapshot restore is a full, reversible rewind of the session narrative, not just scene/character state. Every snapshot (manual or the automatic pre-restore safety snapshot, both created through `web.routes.saves._create_session_snapshot`) captures the session's entire `turn_logs`, `story_journal_entries`, `plot_threads`, and `session_summaries` into `session_snapshots.narrative_json` via `_capture_narrative_json()`. `POST /saves/session/restore` first creates an automatic safety snapshot, then transactionally replaces session state and narrative, deletes pending review requests, and rebuilds `adjudication_records` only from restored turns carrying a valid original request fingerprint. This removes future/unfinished attempt records and keeps restored retry identity aligned with restored history. Old snapshots with `narrative_json IS NULL` still use state-only restore.

New narrative snapshots also capture confirmed combat state and active proposal-context IDs. Restore clears `turn_runs`, restores or clears the encounter, retains frozen semantic audits and archives future applied/rejected proposal context. Pending combat results are never promoted to confirmed state by taking a snapshot. Legacy narrative snapshots without these new keys clear encounter/proposal context rather than import future evidence.

`POST /saves/session/fork` reads a snapshot's scene/state/character fields to seed a new session but does not currently copy `narrative_json` into the forked session's `turn_logs` etc.; a forked session starts with an empty narrative even when branching from a mid-story snapshot. This is pre-existing behavior and out of scope for the restore rewind.

## DM Output Protocol

The system prompt requires these exact delimiter sections:

```text
===NARRATION===
===CHOICES===
===DM_NOTES===
===MEMORY===
```

Optional JSON sections:

```text
===STATE_DELTA===
===THREAD_UPDATES===
```

`THREAD_UPDATES` must use a JSON object with an `updates` array. Example:

```json
{"updates":[{"id":1,"summary":"学徒最后出现在乌鸦酒馆。","next_step":"询问老板娘。"},{"title":"查明银钥匙来历","priority":2,"tags":"支线,钥匙"}]}
```

`parser.parse_dm_text()` is best-effort. If delimiters exist, it parses known sections and normalizes choices. If not, it falls back to legacy heading heuristics or places the text in narration.

Legacy non-streaming calls can ask the model once to reformat missing delimiters, and `TurnPipeline.run_non_streaming()` can make one additional playability repair call for critic warnings such as empty narration or invalid choice count and response-evaluator warnings such as duplicate or outcome-declaring choices. Legacy streaming calls do not do a second repair request; they parse and evaluate best-effort after the stream finishes. Reviewed POST/SSE instead share the same single repair-and-rejudge cycle described above. Their final system message repeats the delimiter contract after unformatted historical examples and before current player intent.

## Memory Model

The app uses a small "memory pyramid":

- Short-term: recent `turn_logs` converted into user/assistant messages.
- Mid-term: latest `story_journal_entries`, created from DM `===MEMORY===`.
- Long-term: `session_summaries` roll up older story journal entries into chapter and campaign summaries.
- World facts: `world_bible_entries` are campaign scoped and recalled by tags.
- Task continuity: `plot_threads` are session scoped and always included when open.

Rollup is deterministic in `orchestrator._maybe_rollup_summaries()`:

- Keep a recent buffer of 12 journal entries.
- Create chapter summaries from chunks of 20 older entries.
- Regenerate campaign summary after at least 3 chapter summaries.
- Remove exact duplicate memory blocks and, when over budget, retain both the early premise and latest progress with an explicit middle-omission marker.

## Route Map

| Method | Path | Purpose |
| --- | --- | --- |
| `GET` | `/` | Home page with active campaign/session and config status. |
| `GET` | `/healthz` | Return only `ok`; not a model-readiness or gameplay check. |
| `GET/POST` | `/auth/login` | Optional owner password login; disabled by default. |
| `POST` | `/auth/logout` | Revoke the authenticated owner session after CSRF validation. |
| `POST` | `/locale` | Set the local interface-language cookie and safely return to the current page. |
| `GET` | `/saves` | Campaign, session, snapshot, restore, and fork UI. |
| `POST` | `/saves/*` | Campaign/session create, select, enter, snapshot, restore, fork. |
| `GET` | `/models` | LLM profile management. |
| `POST` | `/models/*` | Create, update, delete, select, and test profiles. |
| `GET` | `/setup` | Redirect legacy setup links to `/models`. |
| `POST` | `/setup` | Redirect legacy setup submissions to `/models`. |
| `POST` | `/setup/test` | Redirect legacy setup tests to `/models`. |
| `GET` | `/new` | New adventure generator form. |
| `POST` | `/new/propose` | Ask the model for an editable adventure proposal. |
| `POST` | `/new/generate` | Generate an editable, readable world/character preview. |
| `POST` | `/new/return` | Return from preview while preserving the full creation draft and edited names. |
| `POST` | `/new/apply` | Create and select an independent campaign and first session. |
| `GET` | `/game` | Main play page. |
| `POST` | `/game/turn` | Non-streaming turn submission. |
| `POST` | `/game/turn/stream` | SSE turn submission. |
| `POST` | `/game/roll` | Manual dice roll. |
| `POST` | `/game/session/update` | Save scene/state/sidebar notes. |
| `POST` | `/game/world-setup/skip` | Persist the current session's blank-world reminder skip flag. |
| `GET` | `/memory/world` | List WorldBible entries. |
| `GET` | `/memory/world/new` | New WorldBible entry form. |
| `POST` | `/memory/world/new` | Save WorldBible entry. |
| `GET` | `/memory/story` | List StoryJournal entries. |
| `GET` | `/threads` | Plot thread tracker. |
| `POST` | `/threads/*` | Create, update, close, reopen threads. |
| `GET` | `/character/panel` | Character panel partial. |
| `POST` | `/character/save` | Save character sheet JSON text. |
| `POST` | `/character/change/apply` | Validate and apply a pending character/thread/combat/rest/advancement change; already resolved requests are no-ops. |
| `POST` | `/character/change/reject` | Reject a pending change. |
| `GET` | `/character/advancement/panel` | Level, proficiency and eligible milestones. |
| `POST` | `/character/advancement/request` | Prepare a player-selected milestone advancement for confirmation. |
| `GET` | `/combat/panel` | Confirmed combat status and controls. |
| `POST` | `/combat/configure` | Confirm only the player configuration; no enemy or initiative. |
| `POST` | `/combat/start` | Freeze a confirmed custom encounter start for approval. |
| `POST` | `/combat/rest` | Freeze a player-confirmed safe rest for approval. |
| `POST` | `/combat/end` | Explicitly end the confirmed encounter. |
| `POST` | `/character/quick_adjust` | Adjust primary character HP/gold. |
| `POST` | `/character/quick_state` | Save primary character conditions, inventory, and notes. |
| `POST` | `/cheats/save` | Save session cheat directive. |

## Current Limits

- Mechanics cover exploration/social checks and a confirmed single-line solo combat subset. Full 5E grid tactics, spells, saving throws, death saves, multi-PC combat and class-feature progression remain outside this implementation.
- DeepSeek and custom OpenAI-compatible endpoints share one OpenAI-compatible transport; there is no separate native adapter for other provider families yet.
- Tests cover config round-trips, provider presets, LLM endpoint/header behavior, DM parser behavior, context packs, the turn pipeline, selected Web routes, and static UI template expectations.
- `THREAD_UPDATES` is captured as a pending request and can be previewed/applied by the player from the review panel.
- `setup.py` only preserves legacy links by redirecting to `/models`.

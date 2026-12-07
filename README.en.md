<h1 align="center">one_person_dnd</h1>

<p align="center">
  <a href="README.md">中文</a> · <strong>English</strong>
</p>

<p align="center">
  <img src="docs/assets/github/social-preview.en.jpg" width="1280" alt="one_person_dnd: start a DND adventure without a full party; cover showing the solo-adventure interface and a resolved stealth check">
</p>

<p align="center">
  <a href="https://github.com/taogezhizun/one_person_dnd/actions/workflows/ci.yml"><img alt="CI" src="https://github.com/taogezhizun/one_person_dnd/actions/workflows/ci.yml/badge.svg?branch=main"></a>
  <a href="pyproject.toml"><img alt="Python 3.12+" src="https://img.shields.io/badge/Python-3.12%2B-7aa2f7?logo=python&amp;logoColor=white&amp;labelColor=111820"></a>
  <a href="LICENSE"><img alt="MIT License" src="https://img.shields.io/badge/License-MIT-c07643?labelColor=111820"></a>
</p>

<p align="center">
  Bring your character, say what you want to do, and let the adventure begin. AI runs the game while your character and saves stay local; switching between Chinese and English never rewrites saved content.
</p>

<p align="center">
  <a href="#quick-start">90-second setup</a> · <a href="#in-the-app">See the interface</a>
</p>

## Why Play

- **You own the save**: adventure data stays in the project-local SQLite database, with multiple saves, snapshots, restores, and forks.
- **Adjudication precedes narration**: a World Arbiter proposes the action ruling, the rules module freezes checks or basic combat, and an independent Adherence Judge reviews the Narrator. The same technical retry never rerolls.
- **Fight to victory, defeat, or retreat**: confirm your equipment and a custom opponent before resolving initiative, melee/ranged attacks, damage, critical hits, and enemy turns. HP and finite-resource changes still require player approval.
- **The DM proposes; you decide**: character-sheet and plot-thread changes enter a review queue and alter authoritative state only after the player applies them.
- **Continue on your phone**: story and the composer remain on screen; character, world, plot, and system controls move into the adventure drawer.

## In the App

<p align="center">
  <img src="docs/assets/experience-2026-10-04/desktop-en.png" width="1200" alt="Redesigned one_person_dnd English interface using a synthetic adventure; saved story text remains in its original language">
</p>

## From Setup to Your First Turn

You only need the first two steps once; every action then follows the same traceable flow.

```mermaid
flowchart LR
    A["1. Configure a model"] --> B["2. Create an adventure"]
    B --> C["3. Describe an action"]
    C --> D["4. World ruling and frozen rules"]
    D --> E["5. Narration and independent review"]
    E --> F["6. Save story and approve changes"]
```

## Quick Start

Requirement: Python 3.12.

```bash
git clone https://github.com/taogezhizun/one_person_dnd.git
cd one_person_dnd
python3.12 -m venv .venv
source .venv/bin/activate
python -m pip install --upgrade pip
pip install -r requirements.txt
pip install -e .
python -m one_person_dnd
```

The app opens by default at:

```text
http://127.0.0.1:8000
```

Run without opening a browser:

```bash
python -m one_person_dnd --no-browser
```

Override host or port:

```bash
python -m one_person_dnd --host 127.0.0.1 --port 8000 --no-browser
```

The app only listens on loopback addresses unless network exposure is explicitly acknowledged:

```bash
python -m one_person_dnd --host 0.0.0.0 --allow-non-loopback --no-browser
```

Non-loopback mode exposes local saves and model-configuration pages to the network. The built-in same-origin write protection is not authentication; use this mode only on a trusted network or behind separate access control.

See [Local Runtime](docs/LOCAL_RUNTIME.md) for isolated preview copies, optional access protection, backups, and clean packaging. Protection is off by default and does not change the local quick start. This release is a local game preview, not a hosted-service deployment.

See [NAS Deployment](deploy/nas/README.md) for UGREEN self-hosting. On 2026-10-08, fixed HTTPS login, browser layouts and one batch of synthetic data across a single-container restart passed. The owner's private DeepSeek profile configured on the NAS connected successfully and published one non-check observation turn retained after reload. Immediate SSE stages/reconnects, the newer model configuration across another restart, real-phone NAS app use and extended gameplay remain unverified.

## First Playthrough

Choose `English` or `中文` in the top navigation. The preference is stored in a local cookie.

1. Open `/models` and configure a model.
   - Existing profiles appear first. Expand the creation area for the DeepSeek quick-start or an advanced custom OpenAI-compatible profile.
2. Open `/new`, describe an adventure or request an editable proposal, then review its name, chapter, world, and character. Applying it creates an independent adventure, not an overwrite of your current save.
3. Open `/game` and start playing. A world-lore reminder offers generation, manual entry, or a persistent skip when no lore is available. New sessions prioritize the composer; existing sessions prioritize the story.
4. Use the latest DM suggestions in the action deck above the composer; clicking one only fills the action box, so you can edit it before sending.
5. Preview character changes, plot changes, and frozen combat results before applying or rejecting them. “Equipment and encounter setup” can save equipment and Hit Point Dice without creating combat. To start an encounter, also confirm the opponent and escape route, then approve initiative. Each subsequent round must be approved before another can resolve.

## Main Pages

| Page | Purpose |
| --- | --- |
| `/models` | Manage model profiles, test connectivity, and select the active DM. |
| `/new` | Generate a new adventure setup. |
| `/game` | Main play surface. |
| `/saves` | Manage campaigns, sessions, snapshots, restores, and forks. |
| `/memory/world` | Manage WorldBible lore entries. |
| `/memory/story` | Review story memory. |
| `/threads` | Manage plot and quest threads. |

## Reading the Game Page

- **Story Dialog**: the main reading area for the current adventure.
- **Next Action**: describe what you do next. Meaningful exploration/social attempts use one character-based ability check. Explicit expressions such as `d20`, `1d20+5`, or `2d6-1` stay raw manual rolls and do not silently receive another character modifier.
- **System Check**: the World Arbiter proposes a check plan; deterministic rules calculate abilities, proficiency, dice, and outcomes. Neither Narrator nor Judge can change the dice. Retrying the same request replays its frozen result; a completed attempt cannot create a duplicate turn.
- **Action Deck**: the latest DM-provided next steps arranged beside the composer. Click one to fill the input box; older suggestions stay with their turns.
- **System Assessment**: the World Arbiter uses current facts to distinguish automatic actions, checks, impossible actions, clarification, and unsupported rules without reading future dice results.
- **DM Review / Response Review**: warnings when the model output has protocol, playability, duplicate-choice, vague-choice, or outcome-declaring issues.
- **Turn Context**: a readable view of what was included in the prompt, and what was recalled but trimmed by the context budget.
- **Adventure Panel**: character, world, plot-thread, and system controls. On desktop, story history and the panel scroll independently below navigation. On narrow screens, these controls move into a keyboard-accessible drawer while story and action input remain on the main screen.

The default runtime now uses three LLM roles with separate contexts: **World Arbiter → Narrator → Adherence Judge**. They normally use your selected model profile. The Judge reviews world constraints, frozen outcomes, player agency, and unsupported rewards; structured guards still reject invalid numbers, out-of-scope fields, and changes to other sessions. Unreviewed drafts are not published as story. At most one narration repair and one recheck are allowed. A normal turn uses three logical model calls, with two more for narration repair. World Arbiter and Judge each have one additional shape/truncation recovery; Judge and recheck share that allowance. Recovery never rerolls or grants new authority. Retries count toward the persistent turn budget (default cap 10 calls) and deadline; provider transport retries are separate. Cost and latency can exceed the previous single-DM flow. Progress and diagnostics stay in the system area.

`api_config.ini [harness]` defaults to `enabled = true`. Disabling it restores the legacy single-DM path without this semantic review or natural-language basic-combat flow. Multiple roles can still judge incorrectly: valid proposals remain subject to player approval, and the saved character sheet remains authoritative.

Only for `provider = deepseek` with an endpoint precisely on official `api.deepseek.com`, the Judge and post-repair recheck default to thinking high with an output budget of at least 16384 tokens, preserving larger existing values. Compatible aliases `deepseek-chat` / `deepseek-reasoner` select `deepseek-flash`; native `deepseek-flash` / `deepseek-v4-pro` retain their model. World Arbiter and Narrator retain the original configuration; the saved profile is not rewritten. Set `[harness] deepseek_judge_thinking = false` to disable this. Other providers and router services are not replaced. Focused A/B and chapter observations do not establish an overall reliability rate; older non-thinking runs are not acceptance of this new mode.

### Basic Combat Limits

The basic subset follows SRD 5.2.1 and uses `d20` for dice: initiative, single melee/ranged attacks, range disadvantage, hit/critical/damage resolution, enemy movement and attacks, Dodge, Disengage, Dash retreat, opportunity attacks, healing potions, Short Rest Hit Point Dice, and Long Rests. The player explicitly confirms opponent stats and the escape route. Unknown equipment does not receive invented stats; older characters first confirm an editable configuration. Each player action and subsequent enemy turns become one pending result. HP/resources remain unchanged until approval, and another round cannot resolve while one is pending; rejection restores the preceding approved state.

This is a simplified single-lane distance encounter, not complete 5E. Grids/cover, spells, saving throws, class Extra Attack, weapon mastery, and death saves are unsupported. Zero HP means a downed/defeated solo encounter, not a death ruling. You must reach the confirmed escape route; Disengage is not automatic escape. Rest requires confirmed safety and duration, cannot occur during combat, and Long Rest benefits have an interval limit. Rest never replenishes ammunition or potions. Continue the story after victory, retreat, or defeat; rewards still need support and separate approval.

### Milestone Advancement

After confirming Hit Point Dice and Constitution, choose an unclaimed, confirmed closed plot thread as an advancement milestone in the character tab. The player explicitly decides whether it merits advancement; this is not automatic SRD XP eligibility. Only after preview and approval do you gain a level, maximum HP, and one Hit Point Die, using the SRD fixed HP increase. **Current HP does not increase and injuries are not healed**; potions and ammunition remain unchanged. Proficient skill checks follow your level, while manual weapon bonuses still need review. A milestone can be claimed once, and its ledger follows character-sheet snapshot restores. Active combat or conflicting pending changes block advancement. Level 20 is the cap; new class features, spells, feats, and multiclass advancement are not automatically implemented.

Exploration-only characters can use “Save player configuration only” before resting or advancing, without creating an enemy. Rest results also await approval before restoring HP or Hit Point Dice.

This remains a playable Preview, not a stable release or complete 5E. Official private DeepSeek published 13 turns in each of two isolated synthetic batches: a fixed investigation covered acquisition, consumption, rejection, failed-check strategy changes, closure and restore; a natural rescue branch also covered basic combat and explicit milestone advancement. Both resumed failed phases from retained databases across v7/v8, rather than establishing a fresh full-chapter reliability rate for the current version.

The natural run preserves a real counterexample where one copper coin became one gold piece. A separate v9 fixture used the production pipeline and actual approval to add only one copper coin while retaining `gold=10`; one case does not prove every reward or long-form continuity correct. Recorded cumulative model-stage time per published turn had medians around 19/29 seconds, with slow turns around 75/81 seconds, excluding manual review and cross-process recovery waits. Long-term advancement, combat balance and overall reliability remain unverified; screenshots are synthetic demonstrations. See [Release Acceptance and Evidence Boundaries](docs/research/2026-10-06-release-acceptance.md).

## Local Data and Configuration

Runtime data stays inside the project folder so it is easy to back up:

- `api_config.ini`: local configuration. It may contain API keys and is ignored by Git.
- `.one_person_dnd/one_person_dnd.sqlite3`: local SQLite database, ignored by Git.
- `api_config.example.ini`: tracked example configuration.

Model profiles saved from `/models` take priority over the legacy `api_config.ini [llm]` section. If the database has no profiles yet, the app imports an existing `[llm]` config as the default profile.

## Backup

Stop the running app before copying the SQLite file. In WAL mode, copying only the live main database can produce an incomplete backup.

```bash
cp api_config.ini api_config.ini.backup
cp .one_person_dnd/one_person_dnd.sqlite3 .one_person_dnd/one_person_dnd.sqlite3.backup
```

Do not commit `api_config.ini`, `.one_person_dnd/`, or real API keys.

## Developer Notes

Common verification commands:

```bash
python -m compileall -q src/one_person_dnd
python -m unittest discover -s tests -p "test*.py"
```

If the package has not been installed in editable mode:

```bash
PYTHONPATH=src python -m compileall -q src/one_person_dnd
PYTHONPATH=src python -m unittest discover -s tests -p "test*.py"
```

Project structure:

```text
src/one_person_dnd/
  launcher.py              # CLI args, Uvicorn startup, optional browser open
  config.py                # api_config.ini read/write
  llm/                     # OpenAI-compatible client and provider presets
  domain/                  # PlayerAction, ActionAssessment, CharacterSummary, etc.
  adjudication/            # Replayable ability checks and attempt idempotency
  combat/                  # Frozen basic combat, finite resources, and approval transactions
  context/                 # ContextPack and context selection/assembly
  agents/                  # World Arbiter, Narrator, Adherence Judge, guards, recoverable turns, TurnPipeline
  engine/                  # prompts, DM protocol parsing, orchestration, dice, guardrails
  db/                      # SQLite schema, migrations, and repositories
  web/                     # FastAPI routes, canonical turn presenter, Jinja2 templates, static assets
tests/                     # unittest suite
```

More documentation:

- [Multi-Agent Design](docs/MULTI_AGENT_DESIGN.md): runtime roles, recoverable turns, and earlier offline experiments; role comparisons are not gameplay acceptance.
- [Local Runtime](docs/LOCAL_RUNTIME.md): isolated paths, opt-in access protection, backup recovery, and clean wheels.
- [Release Acceptance](docs/research/2026-10-06-release-acceptance.md): current-preview regressions, real gameplay evidence, and remaining limits.
- [AGENTS.md](AGENTS.md): maintenance rules and verification commands for future agents.
- [docs/PRODUCT_DESIGN.md](docs/PRODUCT_DESIGN.md): product position, experience principles, visual direction, and the three bounded optimization rounds.
- [docs/ARCHITECTURE.md](docs/ARCHITECTURE.md): modules, routes, data model, turn flow, prompt, and memory design.
- [docs/RUNBOOK.md](docs/RUNBOOK.md): local running, configuration, backup, troubleshooting, and release checks.

## License and Attributions

The original project code is available under the [MIT License](LICENSE). The required SRD 5.2.1 attribution statement and upstream license texts for bundled browser libraries are in [THIRD_PARTY_NOTICES.md](THIRD_PARTY_NOTICES.md).

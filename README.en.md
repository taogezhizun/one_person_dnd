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

Non-loopback mode exposes local saves and model-configuration pages to the network. The built-in same-origin write protection is not authentication; use this mode only on a trusted network or behind separate access control. Optional access protection is off by default and does not change the local quick start; this release is a local game preview, not a hosted-service deployment.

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
- **System Diagnostics**: protocol, semantic-review, and technical notices stay in the System tab rather than interrupting narration.
- **Turn Context**: a readable view of what was included in the prompt, and what was recalled but trimmed by the context budget.
- **Adventure Panel**: character, world, plot-thread, and system controls. On desktop, story history and the panel scroll independently below navigation. On narrow screens, these controls move into a keyboard-accessible drawer while story and action input remain on the main screen.

The default runtime uses three LLM roles with separate contexts: **World Arbiter → Narrator → Adherence Judge**. Unreviewed drafts are not published as story, and cost/latency can exceed the legacy single-DM flow. `api_config.ini [harness]` defaults to `enabled = true`; disabling it restores the legacy single-DM path without semantic review or natural-language basic combat. Multiple roles can still judge incorrectly: valid proposals remain subject to player approval, and the saved character sheet remains authoritative.

For official DeepSeek profiles, the Judge and post-repair recheck default to thinking high (`[harness] deepseek_judge_thinking = false` disables this), while World Arbiter and Narrator keep the selected configuration.

### Basic Combat Limits

The basic subset follows SRD 5.2.1 and uses `d20` for dice: initiative, single melee/ranged attacks, range disadvantage, hit/critical/damage resolution, enemy movement and attacks, Dodge, Disengage, Dash retreat, opportunity attacks, healing potions, Short Rest Hit Point Dice, and Long Rests. The player explicitly confirms opponent stats and the escape route; each round freezes as a pending proposal before mutating HP or resources.

This is a simplified single-lane distance encounter, not complete 5E. Grids/cover, spells, saving throws, class Extra Attack, weapon mastery, and death saves are unsupported. Zero HP means a downed/defeated solo encounter, not a death ruling. Rest requires confirmed safety and duration and cannot occur during combat.

### Milestone Advancement

After confirming Hit Point Dice and Constitution, choose an unclaimed, confirmed closed plot thread as an advancement milestone in the character tab. Preview and approval grant one level, fixed SRD maximum HP increase, and one Hit Point Die; **current HP does not increase and injuries are not healed**. Exploration-only characters can use “Save player configuration only” before resting or advancing without creating an enemy. Level 20 is the cap; new class features, spells, feats, and multiclass advancement are not implemented.

This remains a playable Preview, not a stable release or complete 5E; see [CHANGELOG.md](CHANGELOG.md) for scope and known limits.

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

Common verification commands (matching CI):

```bash
python scripts/check_architecture.py
python -m compileall -q src/one_person_dnd
for f in src/one_person_dnd/web/static/js/*.js; do node --check "$f"; done
node --test tests/js/*.js
python -m unittest discover -s tests -p "test*.py"
```

Prefix Python commands with `PYTHONPATH=src` if the package is not editable-installed.

Project structure:

```text
src/one_person_dnd/
  launcher.py              # CLI args, Uvicorn startup, optional browser open
  paths.py                 # Local data/config path resolution
  config.py                # api_config.ini read/write
  llm/                     # OpenAI-compatible client and provider presets
  domain/                  # PlayerAction, CharacterSummary, state/thread delta models
  adjudication/            # Replayable ability checks and attempt idempotency
  combat/                  # Frozen basic combat, finite resources, rest, and approval transactions
  advancement/             # Player-selected milestone advancement and level proficiency
  context/                 # ContextPack, versioned fact snapshots, and context assembly
  agents/                  # World Arbiter, Narrator, Adherence Judge, guards, recoverable turns, TurnPipeline
  engine/                  # Prompts, DM protocol parsing, orchestration, dice, guardrails
  db/                      # SQLite schema, migrations, and repositories
  web/                     # FastAPI routes, auth/security, localization, canonical turn presenter, templates, static assets
tests/                     # unittest and JS test suites
```

Maintenance entry: [AGENTS.md](AGENTS.md).

## License and Attributions

The original project code is available under the [MIT License](LICENSE). The required SRD 5.2.1 attribution statement and upstream license texts for bundled browser libraries are in [THIRD_PARTY_NOTICES.md](THIRD_PARTY_NOTICES.md).

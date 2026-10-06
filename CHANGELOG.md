# Changelog

## 0.2.0a1 - 2026-10-06

Playable preview for local use. This is not a stable release or complete D&D 5E implementation.

### Added

- A real World Arbiter, Narrator and independent Adherence Judge pipeline, with frozen rules, bounded repair, durable retry checkpoints and player-approved state changes.
- Basic solo combat: initiative, melee/ranged attacks, damage, limited resources, victory, defeat and retreat. Equipment-only setup, rests and player-selected milestone advancement also use explicit approval.
- A play-first desktop layout and mobile adventure drawer, with focus handling, reachable action input, localized feedback and accessible icon controls.
- Isolated local data/config directories, optional access protection, recovery tests and reproducible gameplay test scripts. No cloud account or deployment is required.

### Fixed

- Snapshot recovery and retry consistency, stale proposal context, duplicate approvals and concurrent retry checkpoint ownership.
- Currency proposals now distinguish whole gold pieces from copper/silver inventory items. A targeted real-model one-copper case passed; arbitrary trades and rewards are not guaranteed correct.
- Browser Markdown sanitization, pending-state feedback and action draft retry identity. Updated bundled DOMPurify and its license.

### Upgrade Notes

- Requires Python 3.12+. Install the updated requirements and package together.
- Back up the local SQLite database and private configuration before upgrading. Use SQLite online backup or stop the app before copying the database; do not omit an active WAL file.
- The application migrates its database to schema 15 on startup. Downgrading the code does not downgrade the database; retain a pre-upgrade backup.
- Reviewed turns normally make three logical LLM calls and can cost more or take longer than the earlier single-DM flow. The official DeepSeek Judge uses a separate thinking configuration by default; `[harness] deepseek_judge_thinking = false` disables that override.

### Known Limits

- Two real-model 13-turn batches exercised chapter closure and a rescue/combat/growth loop. These mixed-version batches and focused fixes do not establish a general reliability rate.
- Semantic review can still miss inconsistencies. Observed median turn time was about 19-29 seconds, with slow turns around 80 seconds.
- Combat and advancement remain a bounded solo subset; full classes, spells, grids, multi-character combat and death saves are not implemented.
- This release does not include Render/Docker deployment assets or publish any cloud service. Local model keys and saves are not part of the repository.

See [release verification](docs/research/2026-10-06-release-acceptance.md) for the final checks and their limits.

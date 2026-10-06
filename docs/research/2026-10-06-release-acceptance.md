# 0.2.0a1 Local Preview Release Verification

## Scope

This candidate updates the local game: semantic multi-agent turns, basic solo combat, milestone advancement, mobile/desktop UX and save/retry consistency. It does not require a cloud account. Render/Docker deployment assets and previous cloud feasibility reports are excluded from this release. Generic local data isolation, optional access protection and security fixes remain available.

All checks in this publication pass use isolated synthetic data or read-only inspection. No new paid LLM calls, real-save migration or cloud deployment are part of publishing this version. Private configuration, runtime databases, backups and coding-agent artifacts are excluded from Git.

## Gameplay Evidence

- [The retained chapter](2026-10-05-chapter-playtest-8-resumed.json) completed 13 turns and 44 cumulative model calls, including failure, changed strategy, approval/rejection, item consumption, closure, snapshot restore and replay without another model call. Its first five turns used v7 and the remaining eight v8; it is not a new all-v9 chapter.
- [The natural rescue](2026-10-05-natural-rescue-persistent.md) completed 13 turns and 44 cumulative model calls, exercising a rescued NPC, a player-confirmed custom combat, potion consumption, milestone growth and snapshot recovery. The larger ship investigation remained open. Its first nine turns used v7 and the final four v8. An incorrect copper-to-gold reward and the Judge's miss remain documented in the original evidence.
- [The separate v9 currency case](2026-10-05-currency-runtime-v9.md) passed with three real role calls and actual approval: exactly one copper inventory item, gold unchanged at 10, original equipment retained, no collateral changes. This focused case does not certify all denominations, trading or long-running rewards.
- Earlier failed batches remain in `docs/research/`; later success does not erase them. LLM review still has false positives and misses. Observed model-stage time had medians around 19 and 29 seconds across the two completed batches; slow turns approached 80 seconds. These are small samples, not end-to-end SLAs.

## Publication Fixes

The final review found two concurrency defects and added regression coverage:

1. Generic proposal approval checked `pending` before acquiring a write transaction, allowing simultaneous confirmation to create duplicate plot threads. Approval and rejection now serialize status checks and updates in one transaction. Two-thread tests cover duplicate approval and approval-versus-rejection.
2. Reviewed turns read checkpoint state before claiming ownership. A preceding request could checkpoint and release in between, allowing the new owner to overwrite its stage or call budget. State is now reloaded in the successful claim transaction. Two-connection tests cover retaining frozen phases and refusing calls beyond the durable budget.

## Verification Status

The publication candidate was exported from the Git index, without excluded working-tree files, into a disposable directory. A new Python 3.12 virtual environment installed the declared dependencies and the newly built wheel; no inherited site packages or editable project install were used.

| Check | Result |
| --- | --- |
| Python regression suite on the release snapshot | 534 tests passed, including the new concurrency cases. |
| Source/script compilation and browser JavaScript | Passed; two JS tests passed. |
| Dependency consistency | `pip check` passed. |
| Real headless Chrome, synthetic model | Retry after failure/refresh preserves one roll and attempt; edited drafts invalidate identity. Review reasons render as text without script execution. |
| Markdown security in Chrome | History, SSE final and refresh passed; five mutation/reparse cases executed no injected scripts. |
| Installed-wheel smoke | Ten page/static endpoints returned HTTP 200, including home, models, saves, game, health, stylesheet, script and image. |
| Wheel contents | All 132 Python/resource files matched the exported sources byte-for-byte and in both file-set directions; six license/notice files matched. No private runtime files or old sanitizer asset. |
| Markdown links and submission scope | No broken local links; eight explicitly excluded cloud/deployment files absent from the snapshot. |
| Secret/path checks | No exact matches for known local model keys and no private config/save paths among Git-eligible files. Broader token-pattern matches in submitted source were deliberate fake-key tests. This is a bounded leak check, not a universal guarantee. |
| Git whitespace check | Passed. |

Wheel: `one_person_dnd-0.2.0a1-py3-none-any.whl`, SHA-256 `a4c94cc967569a68796b99e0fe5f5ce7d254f123f78cb32989a2649f01612d7d`. The wheel is a local verification artifact, not an uploaded release asset. Final report/product-document wording changes after these checks do not alter package sources or resources.

Earlier UI verification covered Chinese/English at 1280x720, 1920x1080, 2560x1440, 320x740, 390x844, 430x932, 768x1024 and 390x500, plus drawer focus and combat/rest/growth controls. There were no layout changes in this publication pass; its new browser checks focus on retry and rendering behavior. These browser tests use synthetic saves and fake model responses, not another live DeepSeek evaluation.

GitHub CI is evaluated separately after push; the local results above are not a claim about a remote job or a deployed game service.

## Upgrade and Limits

Use Python 3.12+, update dependencies, and back up the local SQLite database and private configuration before the first upgraded launch. Startup migrates to schema 15; code rollback does not reverse that migration. See [local runtime and recovery](../LOCAL_RUNTIME.md).

This is a playable preview, not a stable or complete D&D 5E release. Full classes, spells, grids, multi-character combat and death saves are not implemented. A normal reviewed turn uses three logical LLM calls and may use bounded repair; player confirmation is still required for proposed state changes. GitHub publication is separate from deploying a running service.

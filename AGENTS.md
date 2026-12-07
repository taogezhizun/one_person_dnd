# AGENTS.md

`one_person_dnd` is a Python 3.12 (`src/one_person_dnd`) FastAPI + Jinja2 + SQLite local web app. Entrypoint: `python -m one_person_dnd`.

## Verify

```bash
python scripts/check_architecture.py
for f in src/one_person_dnd/web/static/js/*.js; do node --check "$f"; done
node --test tests/js/*.js
python -m compileall -q src/one_person_dnd
python -m unittest discover -s tests -p "test*.py"
```

Use `PYTHONPATH=src` if not editable-installed. For web/template/startup edits, smoke-check `python -m one_person_dnd --no-browser` on `/`, `/models`, `/saves`, `/game`.

## Safety

- Never delete, overwrite, or commit `.one_person_dnd/` (user saves), `api_config.ini` (secrets), or local agent/IDE tool directories (`.cursor*`, `.codex/`, `.claude/`, `.agents/`, `docs/superpowers/`).
- Never leak real API keys in logs, tests, or docs.
- Never run paid live LLM scripts (`scripts/playtest_*.py`, `scripts/evaluate_semantic_agents.py --live`) implicitly.

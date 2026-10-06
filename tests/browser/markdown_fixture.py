"""Loopback browser-security fixture; all data and model outputs are synthetic."""
import json
import sys
import tempfile
from pathlib import Path

import uvicorn
import one_person_dnd.paths as paths_module
from one_person_dnd.paths import AppPaths

temporary = tempfile.TemporaryDirectory(prefix="dnd-markdown-browser-")
root = Path(temporary.name)
paths = AppPaths(root, root / "data", root / "api_config.ini", root / "data/game.sqlite3")
paths.app_dir.mkdir()
paths_module.get_app_paths = lambda: paths

from one_person_dnd.config import AppState, save_app_state
from one_person_dnd.db.conn import get_connection
from one_person_dnd.db.repos import app_settings, campaigns, character_sheets, llm_profiles, sessions, turn_logs, world_bible
from one_person_dnd.web.app import create_app
from one_person_dnd.web.routes import game

fixture_mode = sys.argv[2] if len(sys.argv) > 2 else "markdown"
retry_mode = fixture_mode == "retry"
metrics = {"rolls": 0, "world": 0, "narration": 0, "review": 0}
if retry_mode:
    from one_person_dnd.adjudication.core import SystemRoller

    def counted_roll(self, sides=20):
        metrics["rolls"] += 1
        return 12

    SystemRoller.roll = counted_roll

payload = """## Harbor report

**Safe bold** and *safe emphasis* with [harbor](https://example.com/harbor).

<img src="/missing-synthetic-image" onerror="window.__dndXss=1">
<svg onload="window.__dndXss=2"><script>window.__dndXss=3</script></svg>
<a href="javascript:window.__dndXss=4">unsafe link</a>
<iframe srcdoc="<script>parent.__dndXss=5</script>"></iframe>
""" + '<form><input name="__depth">' + '<div>' * 500 + '</div>' * 500 + '<img onerror="window.__dndXss=6" src="/missing-nested-image"></form>'
story = "===NARRATION===\n" + payload + "\n===CHOICES===\n- Examine the bridge\n- Ask the sailor\n- Inspect the map\n===DM_NOTES===\nBrowser fixture.\n===MEMORY===\nThe harbor report was read."
app = create_app()
conn = get_connection(paths.db_path)
campaign = campaigns.create_campaign(conn, "Synthetic Markdown QA")
session = sessions.create_session(conn, campaign_id=campaign, title="Harbor", current_scene="The public harbor report is available.")
character_sheets.upsert_character_sheet(conn, session_id=session, json_text='{"name":"Traveler","level":1,"hp":10,"max_hp":10,"abilities":{"STR":10,"DEX":10,"CON":10,"INT":10,"WIS":10,"CHA":10}}')
world_bible.insert_world_bible_entry(conn, campaign_id=campaign, type="location", title="Harbor", content="Public information can be read freely.", tags="")
turn_logs.insert_turn_log(conn, session_id=session, turn_index=0, player_text="Read report", dm_text=story, dice_events_json="[]")
profile = llm_profiles.create_profile(conn, name="Offline security fixture", provider="openai_compat", base_url="http://127.0.0.1:9/v1", api_key="", model="fixture", timeout_seconds=5)
app_settings.set(conn, "active_llm_profile_id", str(profile))
conn.commit()
conn.close()
save_app_state(paths.config_path, AppState(active_campaign_id=campaign, active_session_id=session))


class FixtureClient:
    request_timeout_seconds = 5

    def chat(self, messages):
        if "WorldArbiter" in messages[0].content:
            metrics["world"] += 1
            return json.dumps({"intent":"Read report","action_type":"exploration","disposition":"check" if retry_mode else "automatic","basis":["scene:current"],"check_plan":{"ability":"INT","skill":None,"dc":10,"reason":"A hidden alteration requires examination."} if retry_mode else None,"constraints":[],"success_envelope":["Read the alteration"] if retry_mode else [],"failure_envelope":["The ink is unclear; ask the clerk"] if retry_mode else [],"allowed_state_effects":[],"open_questions":[]})
        if "AdherenceJudge" in messages[0].content:
            metrics["review"] += 1
            if retry_mode and metrics["review"] == 1:
                raise TimeoutError("Synthetic Judge interruption")
            if fixture_mode == "reasons":
                return json.dumps({"decision":"revise","issues":[{"code":"world_conflict","evidence":"Harbor report","basis":["scene:current"],"reason":"The keeper needs a credible motive <img src=/reason-injection onerror=window.__dndXss=99>"}],"repair_instruction":"Preserve the keeper's motive."})
            return '{"decision":"pass","issues":[],"repair_instruction":""}'
        metrics["narration"] += 1
        return story


game.create_llm_client = lambda cfg: FixtureClient()

@app.get("/fixture/metrics")
def fixture_metrics():
    conn = get_connection(paths.db_path)
    try:
        return {**metrics, "attempts": [dict(row) for row in conn.execute("SELECT attempt_id, phase FROM turn_runs ORDER BY created_at")], "adjudications": conn.execute("SELECT COUNT(*) FROM adjudication_records").fetchone()[0]}
    finally:
        conn.close()

try:
    uvicorn.run(app, host="127.0.0.1", port=int(sys.argv[1]), log_level="warning")
finally:
    temporary.cleanup()

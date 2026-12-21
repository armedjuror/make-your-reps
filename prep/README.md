# Software Prep Companion integration

Server side of the free Chrome extension [Software Prep Companion](https://github.com/armedjuror/software-prep-companion)
(DSA sheet, LeetCode timer, system design and coding-round prep, job applications). The extension is local-first;
connecting it to MYR adds the plan as a habit, a routine item, the MYR theme, problem-bank updates and the `prep_*`
MCP tools. Spec: `docs/PRD.md` in the extension repo.

## Auth

The extension uses MYR's own OAuth 2.1 server (`integrations/oauth.py`): dynamic registration as a public client
with redirect `https://<extension-id>.chromiumapp.org/`, PKCE, `chrome.identity.launchWebAuthFlow`. The same
bearer tokens authorise `/api/prep/*`. Each call also counts as the connection's heartbeat.

## API (`/api/prep/`, bearer)

| Endpoint | |
|---|---|
| `POST connect` | `{install_id, device_id, client_version}`: registers or revives the connection; a paused prep habit resumes; returns archived prep habits to offer back |
| `POST disconnect` | explicit disconnect: revokes the extension's tokens, archives the habit |
| `GET state?from=` | theme, active prep habit, prompts, day types from `DayPlan` (Normal / Light / Disrupted), latest bank version |
| `POST sync/push`, `GET sync/pull?since=` | opaque records (`SyncRecord`), last write wins on the client's `updated_at`; a global `SyncSeq` orders pulls |
| `PUT habit` | create / update the prep habit from the plan (name, why, identity, reminder, study days). One active prep habit; a hallmarked habit stays closed; an archived one needs `reuse_habit_id` or `create_new` (else 409) |
| `PUT schedule` | per-day targets from `from` onward (past days kept) |
| `PUT progress` | absolute daily totals per module (replace that day's `prep` / `mcp` tracker entries) |
| `POST lifecycle` | `hallmark` / `archive` / `reactivate` / `restructure` |
| `GET/PUT routine` | list routine blocks / link one to the habit or create an "Interview prep" block |
| `GET bank?have=` | the latest imported problem bank, if newer |

Session endpoints for MYR's UI (`/board/api/prep/`): status, `profile/` (GET, `?download=1`, PUT, DELETE), `heatmap/`.
Public: `/prep/uninstalled?iid=` (Chrome opens it after the extension is removed).

## The prep habit

`Habit.kind = 'prep'`, managed like the fitness habits (`MANAGED_HABIT_KINDS`): `prep.habit.expand_prep` reads the
stored schedule and returns one subtask per module with a target, linked to a hidden tracker (`Metric.domain =
'prep'`). A subtask ticks when the day's quantity reaches the plan's minimum (floor); the full target is shown in the
name. So the floor keeps the streak and the productivity score, and missing it is a lapse, through the normal habit
machinery. Light days ask for the floors; disrupted days have no subtasks (and the habit is `on_disrupted=excused`).
Prep subtasks and the habit cannot be ticked by hand (the extension and MCP are the only writers). The habit shows on
the Habits page with a quantity heatmap (`static/board/js/prep.js`).

## Lifecycle

| Trigger | Effect |
|---|---|
| Explicit disconnect | habit archived |
| Uninstall page hit, or no sync for 5 days (`prep.tasks.heartbeat_sweep`, hourly) | connection disconnected, habit paused (no lapses), timeline prompt: archive / keep paused / reconnect |
| Disconnected 7 days, unanswered | habit archived |
| Reconnect | paused habit resumes; archived habits are offered: reactivate or new |
| Plan completed | timeline prompt: hallmark or restructure in the extension |

## MCP (`prep_*` tools in `prep/mcp.py`)

Read: `prep_get_today_plan`, `prep_get_next_item`, `prep_get_revision_due`, `prep_list_weak_topics`,
`prep_get_weekly_summary`, `prep_get_profile`. Write: `prep_start_session`, `prep_log_performance` (idempotent per
session; source `ai`; +1 on the module's tracker until the extension's next total replaces it), `prep_add_custom_item`,
`prep_save_profile` (structured resume profile, versions kept, never the file), `prep_delete_profile`.

Mock interviews (`prep/interview.py`): `prep_get_interview_brief(item_id, session_id?)` returns the interviewer
instructions rendered from the bank's rubrics (the same template the extension uses), and opens the session under the
extension's attempt id if it hasn't synced yet. `prep_mark_phase(session_id, phase)` stores server-timed phase marks on
the attempt. `prep_log_performance` takes an optional `report` (rubric scores, phase minutes, strengths, improvements,
follow-up topics); it is validated and its overall and verdict are recomputed from the scores, and server phase marks
override the AI's timing. `GET /api/prep/state` reports `ai_client` (claude, chatgpt, gemini, perplexity, other) from
the user's most recently used OAuth client that isn't the extension or the web app, so the extension can open that AI
in one click. Quiz history syncs as the `quiz_stat` entity.

## Problem bank

`python manage.py import_prep_bank path/to/bank.json` (from `bank/dist/bank.json` in the extension repo). Connected
users who opt in pull newer releases; MCP tools use it for titles, interview briefs, key points and rubrics (bank 1.2.0
or later is needed for `prep_get_interview_brief`). `prep/testdata/rubrics.json` is a copy for tests.

## Web app

`/prep/app/` serves the Software Prep Companion's pages as a web app for signed-in users (`prep/webapp.py`,
`prep/templates/prep/app.html`, bundle in `static/prep_app/`). The page mints a one-hour bearer token from the session
(`POST /prep/app/token`, CSRF-checked) and then uses the same `/api/prep/` sync as the extension; data is kept in the
browser's IndexedDB. A "Prep" bookmark (virtual, not stored) is added to the reading list while the user has an active
connection. To update the bundle: in the extension repo run `extension/scripts/publish-web.sh <path to this repo>`.

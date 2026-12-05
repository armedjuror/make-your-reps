# Integrations: Strava and the remote MCP server

Spec: *Make Your Reps — Workout & Focus Mode PRD*, sections "Strava integration" and "MCP server".

## Strava

| | |
|---|---|
| Connect | Settings → Integrations → Connect Strava (`/board/api/integrations/strava/auth/` → Strava → `/integrations/strava/callback/`). Scopes `read,activity:read_all,activity:write` (`read_all` so "Only me" activities sync; a grant with only `activity:read` still connects, and the card asks the user to reconnect for private activities). State is signed; tokens are Fernet-encrypted (`crypto.py`) and refreshed 5 min before expiry. |
| Mapping | One screen: Strava sport type → a habit (`habit:<id>`) or a fitness subtask (`step:<activity habit id>:finish` / `:walk`). Defaults on connect: WeightTraining/Workout → "Finish today's workout", Walk/Hike → walk subtask, Run → a habit called run/jog if there is one. Saving re-runs the last 7 days. |
| Inbound | `POST /integrations/strava/webhook` answers 200 at once and queues `process_strava_event` (Celery; inline if the broker is down). The task fetches the activity and keeps only `sport_type`, `start_date_local`, `elapsed_time`, `id` (`StravaActivity`). It ticks with `source="strava"`, idempotent on the activity id. `delete` unticks what that activity ticked (a manual tick stays). `update` re-runs the mapping. Activities MYR uploaded are skipped. The day follows the user's `day_start`. "Finish today's workout" from Strava ticks the whole session day. |
| Deauthorize | The athlete webhook `authorized=false` deletes tokens, mappings and activity rows; MYR logs stay. |
| Outbound | End screen "Save to Strava" → `POST /board/api/integrations/strava/workouts/<id>/` creates a WeightTraining activity: name `MYR · <session>`, local start, elapsed time, a description with exercises, sets × reps and load. "Always save" auto-uploads completed workouts. Focus sessions are never uploaded. |
| Capacity | `STRAVA_ATHLETE_CAP` (default 1, single-player mode). Once reached, new users see "Strava sync is in limited beta". |

### Deploy

```
STRAVA_CLIENT_ID=...            # strava.com/settings/api
STRAVA_CLIENT_SECRET=...
STRAVA_REDIRECT_URI=https://makeyourreps.com/integrations/strava/callback/   # default; callback domain must match on Strava
STRAVA_VERIFY_TOKEN=<random>    # webhook handshake
STRAVA_ATHLETE_CAP=1            # raise to 10 after self-upgrading on Strava's API page
INTEGRATIONS_TOKEN_KEY=<Fernet key>   # optional; otherwise derived from SECRET_KEY

python manage.py migrate
python manage.py strava_webhook create      # prints the subscription id
STRAVA_SUBSCRIPTION_ID=<that id>            # rejects events from any other subscription
```

Celery workers must run for inbound events (they fall back to inline processing if the broker is unreachable).
Submit Strava's capacity review once inbound and outbound both work, with screenshots of the Connect
button, the mapping screen and the "Save to Strava" end screen.

## MCP server

`https://makeyourreps.com/mcp`: Streamable HTTP (JSON responses, stateless), protocol versions
2025-11-25 / 2025-06-18 / 2025-03-26 / 2024-11-05.

**Auth (OAuth 2.1).** `/.well-known/oauth-protected-resource` → `/.well-known/oauth-authorization-server`
→ dynamic client registration at `/oauth/register` (public clients) → `/oauth/authorize` (PKCE S256,
MYR login, consent screen) → `/oauth/token` (1 h access, 60-day rotating refresh) → `/oauth/revoke`.
Only token hashes are stored. Settings → Integrations lists connected apps with Disconnect.

**Tools.** `get_fitness_profile`, `get_plan`, `get_today`, `get_exercises`, `get_logs`, `list_habits`,
`list_tasks`, `list_routines`, `get_insights` (read-only; private items and the system habit are never
returned), plus `propose_changes`, `apply_proposal`, `undo_proposal`. There are no logging tools.

**Proposals** (`proposals.py`). The 14 change types from the PRD. `propose_changes` validates each
change with the app's own rules and stores a plain-English summary; it changes nothing. `apply_proposal`
applies the whole set once, all or nothing, within 30 minutes, re-validating against current data.
Plan changes must also pass `fitness.builder.validate`: a change that adds a hard-rule violation
rejects the proposal; violations the plan already had don't count against the AI. Swaps must fit the
profile's equipment, setting and flagged joints. Every applied proposal is listed in Settings →
Integrations → AI changes with Undo for 7 days. `habit.pause` sets the new `paused` status: the habit
leaves the timeline and streaks but stays on the Habits page with a Resume button.

**Prompts (skills).** `curate_fitness_plan`, `weekly_checkin`, `analyse_habits`, `routine_tuneup`,
`focus_review`; each ends in a proposal the user approves.

Connect from Claude: add a custom connector with the URL above and sign in when asked.

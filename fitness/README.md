# Fitness and focus mode

Server-side plans, rotating habit subtasks, a full-screen player for workouts and Pomodoro, and an
onboarding rule engine. Spec: *Make Your Reps — Workout & Focus Mode PRD*.

## Commands

```
python manage.py import_exercises [path] [--dry-run] [--keep-missing]   # default path: fitness/fixtures/exercises.json
python manage.py import_exercises --inbox <folder> [--dry-run]          # unpack a pipeline export, then import
python manage.py seed_my_plan --user <id> --start YYYY-MM-DD           # hand-written plan for one user
```

Onboarding (`POST /board/api/fitness/onboarding/`) creates the launch templates on first use.

## Exercise library contract

`exercises.json` is an array of objects validated by `schemas/exercise.schema.json` (additional
properties are rejected). Assets live under `MEDIA_ROOT/fitness/` (imports) or `static/fitness/` (seed):

| File | Required | Notes |
|---|---|---|
| `stills/<id>.png` | yes | Lists, "Up next", reduced motion and the fallback for a missing clip |
| `clips/<id>.glb` | no | One animation per exercise; the still shows until it exists |
| `mannequin.glb` | no | Shared model. When present, every muscle name must have a mesh (`quads`, `quads_l`/`quads_r`, `muscle_quads`; `core` is drawn as `abs`) |

- `animation = {clip, loop_ms, camera, peak, still, side?}`. `camera` is a preset (`front`, `side`,
  `back`, `three_quarter`, `top`) or `{yaw, pitch, distance?}`. `peak` is the 0–1 point of the loop the
  still is taken from.
- `side`: `"right"` for unilateral clips (the player mirrors the model for the left side), `"both"` for
  bilateral and alternating moves (dead bug, bird dog), which are never mirrored.
- `avoid` and `steps` are lists of strings.
- Import upserts by `id`, checks regression/progression links, bumps `library_version` and never deletes:
  ids missing from the file are marked `retired` (use `--keep-missing` for partial batches).

## Importing an animation-pipeline export

Drop the export into one folder and run `import_exercises --inbox <folder>`:

- `exercises_batch_*.json`: metadata + keyframe source (a list, or `{"exercises": [...]}`); keyframes,
  props and other pipeline-only keys are left out, `muscles.primary/secondary` become the muscle lists,
  `camera.default` becomes `animation.camera`, `alternating: true` forces `side: "both"`.
- `mannequin.glb` (optional) and any `*.zip` holding `<id>.glb` clips and `<id>.png` stills, in any
  folder layout; other members are skipped.

Or upload the same files as one zip at **/internal/exercises/** (superusers): *Check bundle* runs a
dry run and shows the diff, *Import* applies it. The last 20 dashboard imports are listed there.

The whole run is rehearsed in a temporary copy first; if anything fails validation, nothing on disk or
in the database changes. On success the assets land in `MEDIA_ROOT/fitness/` (outside git, kept across
deploys) and the batches are merged into `MEDIA_ROOT/fitness/exercises.json` (batch wins on the same
id; seeded from `fixtures/exercises.json` the first time). Assets are looked up in media first, then
the seed copies in `static/fitness/`. Production needs `/media/` served (nginx `location /media/`) and
`client_max_body_size` large enough for the bundle.

## Map to the PRD

| PRD | Code |
|---|---|
| Habit kinds health / activity | `board.Habit.kind` |
| Subtasks, rotating | `board.HabitStep` (stable `key`, `rule`) + `fitness.program.expand()` |
| TrackerLog, source | `board.MetricEntry.source` |
| SubtaskLink | `HabitStep.metric` + `HabitStep.rule`, evaluated in `fitness.links` |
| Program → Phase → DayTemplate | `fitness.models` (weeks are calendar weeks from the start date's Monday) |
| Step list / FocusPlayer | `fitness/steps.py`, `static/board/js/focus-player.js` |
| Renderer | `static/js/exercise3d.js` (three.js 0.170.0 via the page's import map) |
| Rule engine / builder | `fitness/rules.py`, `fitness/builder.py`, `fitness/templates_data.py` |
| Timeline items | `fitness/timeline.py` (computed, never stored) |
| Pomodoro focus mode | `focus` app |
| Strava (inbound + outbound) | `integrations/strava.py`, see `integrations/README.md` |
| Share poster (workout / focus) | `static/board/js/activity-poster.js` (drawing helpers from `share-poster.js`) |
| Stickers | `fitness/stickers.py` (rules), `GET /board/api/fitness/stickers/`; artwork in `activity-poster.js` |
| PRs become achievements | `first_pr`, `prs_10` in `board/fixtures/achievements.json` (`python manage.py loaddata achievements`) |
| MCP server (tools, proposals, prompts) | `integrations/` (`/mcp`, `/oauth/*`), see `integrations/README.md` |

# Seed data — full-tree seeder

The seeder walks **every file** under the seed root (e.g. `seed-data copy`).

## Destinations

| Route | Paths (examples) | Where it goes |
|-------|------------------|---------------|
| `db.notes` | `notes/notes.json` | Postgres `notes` |
| `db.tasks` | `tasks/tasks.json` | Postgres `tasks` |
| `db.calendar` | `calendar/events.json` | Postgres `calendar_events` |
| `db.conversations` | `conversations/*.json` | Postgres `conversations` + `messages` |
| `db.memory_profile` | `profile/profile.json`, `profile/personas.json` | Postgres `memory_items` (+ disk) |
| `db.memory_feedback` | `feedback-samples.json` (any depth) | Postgres `memory_items` (+ disk) |
| `disk` | everything else (docs, mail, brand, ics, csv, phrases, …) | `DATA_DIR/seed/<relpath>` |

**Also:** every non-empty file is mirrored under `DATA_DIR/seed/` and listed in `seed_manifest.json`.

Documents / mail / transcripts are mirrored now; **vector/RAG ingest is M6+** (same files, later pipeline).

## Commands

```powershell
docker compose up -d

uv run python -m app.seed inspect --path ".\seed-data copy"
uv run python -m app.seed load --path ".\seed-data copy"

# DB only, no disk mirror:
uv run python -m app.seed load --path ".\seed-data copy" --no-mirror
```

Add more folders from the assignment tree into the same seed root — `inspect` will classify them automatically; new unknown paths default to `disk`.

# Project folder structure (M2+)

```text
src/app/
  settings.py
  paths.py
  logging_config.py
  observability.py
  errors.py
  db/
    base.py
    session.py
    history.py
    models/                 # one ORM model per file
      __init__.py
      mixins.py
      note.py
      task.py
      calendar_event.py
      conversation.py
      message.py
      workflow.py
      memory.py
      change_history.py
    repositories/           # one repository per file
      __init__.py
      note.py
      task.py
      message.py
      retention.py
  schemas/                  # Pydantic DTOs (API / validation)
    __init__.py
    note.py
    task.py
    ...
  services/                 # business rules
    notes.py
    tasks.py
    calendar.py
    files.py
    hooks.py
    idempotency.py
  api/
    deps.py
    errors.py
    middleware.py
    v1/
      router.py
      notes.py
      tasks.py
      calendar.py
      files.py
  main.py                   # FastAPI app

alembic/
  env.py
  versions/
    20261215_0001_m2_initial.py
```

## Rules

- **models/** = SQLAlchemy tables (database shape)
- **schemas/** = Pydantic create/update/read (API shape) — used heavily from M3
- **repositories/** = data-access only; no HTTP
- Do not put multiple unrelated models in one file

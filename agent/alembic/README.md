# Alembic (autogenerate)

## Why you got `pass`

Your `env.py` mixed:

```python
from src.app.db.base import Base   # Base A
from app.db import models          # models on Base B (or never loaded)
```

Autogenerate compares **DB** to `target_metadata = Base.metadata`. If that `Base` has no tables → empty migration (`pass`).

## Fix

Use **one** import path and import model classes explicitly (see current `env.py`):

```python
from app.db.base import Base
from app.db.models import Note, Task, Message, ...
target_metadata = Base.metadata
```

Check before generating:

```powershell
uv run python -c "from app.db.base import Base; from app.db.models import Note, Task; print(sorted(Base.metadata.tables.keys()))"
```

Must print table names. If `[]`, stop — do not autogenerate.

## Generate

```powershell
uv add psycopg2-binary
docker compose down -v
docker compose up -d db
# delete empty files under alembic/versions/ (keep folder)
uv run alembic revision --autogenerate -m "m2_initial"
uv run alembic upgrade head
```

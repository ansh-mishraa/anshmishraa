from pathlib import Path

from app.seed.discover import classify, discover_seed_files
from app.seed.loaders import _as_list, _recurrence_fields, inspect_seed


def test_as_list_unwraps_owner_wrappers() -> None:
    assert len(_as_list({"tasks": [{"id": "tk-001"}, {"id": "tk-002"}]})) == 2
    assert len(_as_list({"events": [{"id": "ev-001"}]})) == 1
    assert len(_as_list({"notes": [{"id": "nt-001"}]})) == 1


def test_nested_recurrence() -> None:
    rrule, extras = _recurrence_fields(
        {
            "recurrence": {
                "rrule": "FREQ=WEEKLY;BYDAY=MO",
                "exdates": ["2026-01-26"],
                "overrides": [{"original_start": "2026-02-26T14:30:00"}],
            }
        }
    )
    assert rrule == "FREQ=WEEKLY;BYDAY=MO"
    assert extras is not None
    assert extras["exdates"] == ["2026-01-26"]
    assert "overrides" in extras


def test_classify_routes() -> None:
    assert classify("notes/notes.json")[0] == "db.notes"
    assert classify("tasks/tasks.json")[0] == "db.tasks"
    assert classify("calendar/events.json")[0] == "db.calendar"
    assert classify("conversations/c05-family-and-commitments.json")[0] == "db.conversations"
    assert classify("profile/profile.json")[0] == "db.memory_profile"
    assert classify("feedback-samples.json")[0] == "db.memory_feedback"
    assert classify("documents/work/alpha/x.pdf")[0] == "disk"
    assert classify("mail/threads/a.eml")[0] == "disk"
    assert classify("tasks/old-todo-export.csv")[0] == "disk"


def test_inspect_covers_every_file() -> None:
    root = Path("seed-data copy")
    if not root.exists():
        return
    files = discover_seed_files(root)
    assert len(files) >= 20
    report = inspect_seed(root)
    assert report["file_count"] == len(files)
    assert "by_route" in report
    rels = {f["rel"] for f in report["files"]}
    assert "notes/notes.json" in rels
    assert "tasks/tasks.json" in rels
    assert "calendar/events.json" in rels
    assert "profile/profile.json" in rels

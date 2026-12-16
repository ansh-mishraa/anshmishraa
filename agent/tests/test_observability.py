from __future__ import annotations

from app.observability import find_run_dir, start_run
from app.settings import get_settings


def test_entries_share_run_id() -> None:
    obs = start_run()
    a = obs.record("boot", status="ok", duration_ms=1.5)
    b = obs.record("work", status="ok", cost=0.0)
    assert a.run_id == b.run_id == obs.run_id
    rows = obs.read_entries()
    assert len(rows) == 2
    assert {r["run_id"] for r in rows} == {obs.run_id}
    assert find_run_dir(obs.run_id).is_dir()


def test_span_records_duration_and_scrubs_secrets() -> None:
    obs = start_run()
    with obs.span("unit", api_key="should-hide", items=3) as bag:
        bag["cost"] = 0.01
    rows = obs.read_entries()
    assert len(rows) == 1
    assert rows[0]["duration_ms"] is not None
    assert rows[0]["cost"] == 0.01
    assert rows[0]["measures"]["api_key"] == "***"
    assert rows[0]["measures"]["items"] == 3


def test_run_folder_under_data_dir() -> None:
    settings = get_settings()
    obs = start_run(settings)
    assert str(settings.data_dir.resolve()) in str(obs.run_dir.resolve())

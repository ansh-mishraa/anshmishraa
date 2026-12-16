from __future__ import annotations

from pathlib import Path

from app.paths import get_path_layout, set_data_dir
from app.settings import get_settings


def test_data_dir_created(tmp_path: Path) -> None:
    layout = get_path_layout()
    assert layout.root.exists()
    assert layout.runs.exists()
    assert layout.logs.exists()
    assert layout.observability.exists()


def test_move_data_dir(tmp_path: Path) -> None:
    other = tmp_path / "external-drive" / "assistant-data"
    layout = set_data_dir(other, settings=get_settings().model_copy(update={"data_dir": other}))
    assert layout.root == other.resolve()
    assert layout.runs.is_dir()

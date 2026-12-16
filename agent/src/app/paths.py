from __future__ import annotations

from pathlib import Path

from app.settings import Settings, get_settings


class PathLayout:
    def __init__(self, root: Path) -> None:
        self.root = root.resolve()
        self.observability = self.root / "observability"
        self.runs = self.observability / "runs"
        self.logs = self.root / "logs"
        self.settings_file = self.root / "settings.json"

    def ensure(self) -> PathLayout:
        for path in (self.root, self.observability, self.runs, self.logs):
            path.mkdir(parents=True, exist_ok=True)
        return self


def get_path_layout(settings: Settings | None = None) -> PathLayout:
    cfg = settings or get_settings()
    return PathLayout(Path(cfg.data_dir)).ensure()


def set_data_dir(path: Path | str, settings: Settings | None = None) -> PathLayout:
    cfg = settings or get_settings()
    new_root = Path(path).expanduser().resolve()
    updated = cfg.model_copy(update={"data_dir": new_root})
    return PathLayout(updated.data_dir).ensure()

from __future__ import annotations

from pathlib import Path

from app.errors import AppError
from app.settings import Settings, get_settings


class PathNotAllowedError(AppError):
    pass


class FileService:
    def __init__(self, settings: Settings | None = None) -> None:
        self.settings = settings or get_settings()

    def resolve_allowed(self, user_path: str | Path) -> Path:
        target = Path(user_path).expanduser().resolve()
        roots = self.settings.workspace_root_list()
        if not roots:
            raise PathNotAllowedError(
                "No WORKSPACE_ROOTS configured. Set allowlisted folders in .env."
            )
        for root in roots:
            try:
                target.relative_to(root)
                return target
            except ValueError:
                continue
        raise PathNotAllowedError(f"Path is outside workspace roots: {target}")

    def read_text(self, user_path: str | Path) -> str:
        path = self.resolve_allowed(user_path)
        if not path.is_file():
            raise AppError(f"Not a file: {path}")
        return path.read_text(encoding="utf-8")

    def write_text(self, user_path: str | Path, content: str) -> Path:
        path = self.resolve_allowed(user_path)
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(content, encoding="utf-8")
        return path

    def list_dir(self, user_path: str | Path) -> list[str]:
        path = self.resolve_allowed(user_path)
        if not path.is_dir():
            raise AppError(f"Not a directory: {path}")
        return sorted(p.name for p in path.iterdir())

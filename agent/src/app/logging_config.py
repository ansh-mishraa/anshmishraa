from __future__ import annotations

import logging
import re
from typing import Iterable

from app.paths import get_path_layout
from app.settings import Settings, get_settings


class SecretRedactingFilter(logging.Filter):
    def __init__(self, secrets: Iterable[str]) -> None:
        super().__init__()
        parts = [re.escape(s) for s in secrets if s]
        parts.sort(key=len, reverse=True)
        self._pattern = re.compile("|".join(parts)) if parts else None

    def filter(self, record: logging.LogRecord) -> bool:
        if self._pattern is not None:
            record.msg = self._redact(str(record.msg))
            if record.args:
                if isinstance(record.args, dict):
                    record.args = {k: self._redact(str(v)) for k, v in record.args.items()}
                else:
                    record.args = tuple(self._redact(str(a)) for a in record.args)
        return True

    def _redact(self, text: str) -> str:
        if self._pattern is None:
            return text
        return self._pattern.sub("***", text)


def configure_logging(settings: Settings | None = None) -> logging.Logger:
    cfg = settings or get_settings()
    layout = get_path_layout(cfg)

    root = logging.getLogger()
    root.handlers.clear()
    root.setLevel(cfg.log_level)

    formatter = logging.Formatter(
        fmt="%(asctime)s %(levelname)s [%(name)s] %(message)s",
        datefmt="%Y-%m-%dT%H:%M:%S",
    )

    stream = logging.StreamHandler()
    stream.setFormatter(formatter)

    file_handler = logging.FileHandler(layout.logs / "app.log", encoding="utf-8")
    file_handler.setFormatter(formatter)

    redactor = SecretRedactingFilter(cfg.secret_values())
    stream.addFilter(redactor)
    file_handler.addFilter(redactor)

    root.addHandler(stream)
    root.addHandler(file_handler)

    logger = logging.getLogger("app")
    logger.debug("logging configured level=%s", cfg.log_level)
    return logger

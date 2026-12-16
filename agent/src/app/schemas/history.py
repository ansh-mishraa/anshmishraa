from __future__ import annotations

from datetime import datetime
from typing import Any

from pydantic import BaseModel, ConfigDict


class HistoryRead(BaseModel):
    """One saved state of a record. Pass `version` to POST .../restore/{version}."""

    model_config = ConfigDict(from_attributes=True)

    version: int
    reason: str  # create | update | delete | undelete | restore:<n>
    created_at: datetime
    snapshot: dict[str, Any]

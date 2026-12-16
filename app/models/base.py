from datetime import datetime

from beanie import Document
from pydantic import ConfigDict, Field

from app.core import timeutil as tu


class BaseDoc(Document):
    """Base for every collection: enum values stored as plain strings + created_at."""
    model_config = ConfigDict(use_enum_values=True, populate_by_name=True)
    created_at: datetime = Field(default_factory=lambda: tu.utcnow())

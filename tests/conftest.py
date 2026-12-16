import os
from datetime import timedelta

import httpx
import pytest
from beanie import init_beanie
from mongomock_motor import AsyncMongoMockClient

os.environ["APP_ENV"] = "test"
os.environ["MONGO_URI"] = "mongomock://memory"

from app.config import settings  # noqa: E402
from app.core import rate_limit, timeutil as tu  # noqa: E402
from app.main import app  # noqa: E402
from app.models import ALL_MODELS  # noqa: E402
from app.services.email_service import EmailService  # noqa: E402
from app.services.realtime import RealtimeService  # noqa: E402


@pytest.fixture(autouse=True)
async def db(tmp_path):
    settings.APP_ENV = "test"
    settings.RATE_LIMIT_ENABLED = False
    settings.SMTP_USER = ""
    settings.OUTBOX_DIR = str(tmp_path / "outbox")
    client = AsyncMongoMockClient()
    await init_beanie(database=client["smartpak_test"], document_models=ALL_MODELS)
    EmailService.sent.clear()
    RealtimeService.capture, RealtimeService.events = True, []
    rate_limit.reset()
    yield client


@pytest.fixture
async def client():
    async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://test") as c:
        yield c


class Clock:
    """Frozen clock: tu.utcnow() returns a fixed instant until advanced."""
    def __init__(self):
        self._real = tu.utcnow
        self.now = self._real().replace(microsecond=0)

    def advance(self, **kw):
        self.now += timedelta(**kw)
        return self.now

    def __call__(self):
        return self.now


@pytest.fixture
def clock(monkeypatch):
    c = Clock()
    monkeypatch.setattr(tu, "utcnow", c)
    return c

"""Motor client + Beanie initialisation. ``mongomock://`` URIs use an in-memory DB (demo / tests)."""
import logging

from beanie import init_beanie
from motor.motor_asyncio import AsyncIOMotorClient

from app.config import settings
from app.models import ALL_MODELS

log = logging.getLogger("smartpak.db")
_client = None


async def init_db(client=None):
    global _client
    if client is None:
        if settings.use_mock_db:
            from mongomock_motor import AsyncMongoMockClient
            client = AsyncMongoMockClient()
            log.info("Using in-memory MongoDB (mongomock)")
        else:
            client = AsyncIOMotorClient(settings.MONGO_URI, serverSelectionTimeoutMS=8000)
            log.info("Connecting to MongoDB ...")
    _client = client
    await init_beanie(database=client[settings.MONGO_DB], document_models=ALL_MODELS)
    return client


async def close_db():
    if _client is not None and not settings.use_mock_db:
        _client.close()

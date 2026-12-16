"""FastAPI application + Socket.IO ASGI wrapper. Run with:  uvicorn app.main:asgi_app --reload"""
import inspect
import logging
from contextlib import asynccontextmanager

import socketio
from fastapi import FastAPI
from fastapi.middleware.cors import CORSMiddleware

from app.config import settings
from app.core.errors import register_handlers
from app.core.logging import setup_logging
from app.database import close_db, init_db
from app.routers import admin, auth, bookings, gate, lots, notifications
from app.services.realtime import sio
from app.services.scheduler import Scheduler

log = logging.getLogger("smartpak")


@asynccontextmanager
async def lifespan(_: FastAPI):
    setup_logging()
    await init_db()
    if settings.AUTO_SEED or settings.use_mock_db:
        from app.seed import seed_if_empty
        await seed_if_empty()
    Scheduler.start()
    log.info("SmartPak API ready - docs at /docs")
    yield
    Scheduler.shutdown()
    await close_db()


app = FastAPI(title="SmartPak API", version="1.0.0", description="Smart City Online Parking & Management System", lifespan=lifespan)
_cors = dict(allow_origins=settings.cors_list or ["*"], allow_origin_regex=r"https?://(localhost|127\.0\.0\.1)(:\d+)?|https://.*\.vercel\.app",
             allow_credentials=True, allow_methods=["*"], allow_headers=["*"])
if not settings.is_production and "allow_private_network" in inspect.signature(CORSMiddleware.__init__).parameters:
    _cors["allow_private_network"] = True  # lets a public (https) site call a backend running on localhost
app.add_middleware(CORSMiddleware, **_cors)
register_handlers(app)

for r in (auth.router, lots.router, bookings.router, gate.router, notifications.router, admin.router):
    app.include_router(r, prefix="/api/v1")


@app.get("/health", tags=["Health"])
@app.get("/api/v1/health", tags=["Health"], include_in_schema=False)
async def health():
    return {"status": "ok", "app": "SmartPak", "env": settings.APP_ENV}


asgi_app = socketio.ASGIApp(sio, other_asgi_app=app, socketio_path="/socket.io")

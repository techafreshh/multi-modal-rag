import asyncio

from fastapi import APIRouter, HTTPException

from celery_worker import app as _celery_app

router = APIRouter(prefix="/health", tags=["health"])


@router.get("")
async def health():
    return {"status": "ok", "version": "0.1.0"}


@router.get("/celery")
async def celery_health():
    try:
        pong_map = await asyncio.to_thread(
            _celery_app.control.inspect(timeout=3.0).ping
        )
    except Exception as exc:
        raise HTTPException(
            status_code=503, detail=f"Celery inspect failed: {exc}"
        ) from exc

    if not pong_map:
        raise HTTPException(
            status_code=503, detail="No Celery workers responded within 3s"
        )

    return {
        "status": "ok",
        "workers": [
            {"name": name, "ok": payload.get("ok")}
            for name, payload in pong_map.items()
        ],
    }

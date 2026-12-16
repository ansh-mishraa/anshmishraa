from __future__ import annotations

from fastapi import APIRouter

from app.api.v1 import agents, calendar, files, jobs, knowledge, llm, memory, notes, stream, tasks, uploads

api_v1 = APIRouter(prefix="/v1")
api_v1.include_router(notes.router)
api_v1.include_router(tasks.router)
api_v1.include_router(calendar.router)
api_v1.include_router(files.router)
api_v1.include_router(jobs.router)
api_v1.include_router(uploads.router)
api_v1.include_router(stream.router)
api_v1.include_router(llm.router)
api_v1.include_router(knowledge.router)
api_v1.include_router(agents.router)
api_v1.include_router(memory.router)


@api_v1.get("/health")
async def health() -> dict:
    return {"status": "ok", "version": "v1"}

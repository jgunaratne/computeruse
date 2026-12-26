"""HTTP API for chats with the agent (see threads.py). The live part is the ordinary session socket."""

from __future__ import annotations

from typing import Any

from fastapi import APIRouter, HTTPException, Request, Response
from pydantic import BaseModel, Field

from computeruse.server.schemas import RunOverrides, session_to_json
from computeruse.server.threads import ThreadError, ThreadService

router = APIRouter(prefix="/api/threads")


class ThreadCreate(BaseModel):
    backend: str
    model: str | None = None


class ThreadUpdate(BaseModel):
    title: str | None = Field(default=None, max_length=120)
    backend: str | None = None
    model: str | None = None


class ThreadMessage(BaseModel):
    text: str = Field(min_length=1, max_length=20_000)
    overrides: RunOverrides | None = None
    script: list[dict[str, Any]] | None = None  # run this instead of a model (demos and tests)


class NoteCreate(BaseModel):
    text: str = Field(min_length=1, max_length=300)


def _threads(request: Request) -> ThreadService:
    return request.app.state.orch.threads


def _detail(svc: ThreadService, thread_id: str) -> dict[str, Any]:
    thread = svc.get(thread_id)
    return {**svc.summary(thread), "sessions": [session_to_json(r) for r in svc.records(thread)]}


@router.get("")
def thread_list(request: Request) -> list[dict[str, Any]]:
    svc = _threads(request)
    return [svc.summary(t) for t in svc.list()]


@router.post("", status_code=201)
def thread_create(request: Request, req: ThreadCreate) -> dict[str, Any]:
    svc = _threads(request)
    catalog = request.app.state.orch.catalog
    return svc.summary(svc.create(req.backend, req.model or catalog.default_model() or "scripted"))


@router.get("/{thread_id}")
def thread_get(request: Request, thread_id: str) -> dict[str, Any]:
    try:
        return _detail(_threads(request), thread_id)
    except ThreadError as e:
        raise HTTPException(e.status, str(e)) from e


@router.patch("/{thread_id}")
def thread_update(request: Request, thread_id: str, req: ThreadUpdate) -> dict[str, Any]:
    svc = _threads(request)
    try:
        return svc.summary(svc.update(thread_id, title=req.title, backend=req.backend, model=req.model))
    except ThreadError as e:
        raise HTTPException(e.status, str(e)) from e


@router.delete("/{thread_id}", status_code=204)
async def thread_delete(request: Request, thread_id: str) -> Response:
    try:
        await _threads(request).delete(thread_id)
    except ThreadError as e:
        raise HTTPException(e.status, str(e)) from e
    return Response(status_code=204)


@router.post("/{thread_id}/messages", status_code=202)
async def thread_send(request: Request, thread_id: str, req: ThreadMessage) -> dict[str, Any]:
    svc = _threads(request)
    try:
        session_id, started = await svc.send(
            thread_id, req.text, script=req.script,
            overrides=req.overrides.model_dump(exclude_none=True) if req.overrides else None)
        return {"session_id": session_id, "started": started, "thread": _detail(svc, thread_id)}
    except ThreadError as e:
        raise HTTPException(e.status, str(e)) from e


@router.post("/{thread_id}/memory", status_code=201)
def note_add(request: Request, thread_id: str, req: NoteCreate) -> dict[str, Any]:
    svc = _threads(request)
    try:
        return svc.summary(svc.remember(thread_id, req.text))
    except ThreadError as e:
        raise HTTPException(e.status, str(e)) from e


@router.delete("/{thread_id}/memory/{note_id}")
def note_delete(request: Request, thread_id: str, note_id: str) -> dict[str, Any]:
    svc = _threads(request)
    try:
        return svc.summary(svc.forget(thread_id, note_id))
    except ThreadError as e:
        raise HTTPException(e.status, str(e)) from e

"""
services/lorekeeper/handler.py

In-memory job registry for Lorekeeper runs, mirroring ``ResearchHandler``: a recap
run is a multi-second background task, so routes start it, poll status / stream
progress over SSE, then fetch the result. The durable artifacts are the drafts the
run writes into ``<vault>/_inbox/``; the in-memory entry only tracks progress and
the run summary, so nothing is persisted to disk here.
"""

from __future__ import annotations

import asyncio
import logging
import time
from typing import Awaitable, Callable, Dict, List, Optional

from services.lorekeeper.service import LorekeeperService, RunResult

logger = logging.getLogger(__name__)

LLM = Callable[[List[Dict[str, str]]], Awaitable[str]]


def serialize_result(result: RunResult) -> dict:
    return {
        "message": result.message,
        "entity_count": result.entity_count,
        "note_count": result.note_count,
        "drafts": [
            {
                "title": d.title,
                "mode": d.mode,
                "vault_path": d.vault_path,
                "entity_type": d.entity_type,
                "appends_to": d.appends_to,
            }
            for d in result.drafts
        ],
    }


class LorekeeperHandler:
    """Tracks background recap→draft jobs by id."""

    def __init__(self) -> None:
        self._jobs: Dict[str, dict] = {}

    def start(
        self,
        job_id: str,
        recap_md: str,
        llm: LLM,
        owner: str = "",
        session_label: str = "",
    ) -> dict:
        entry = {
            "task": None,
            "status": "running",
            "progress": {},
            "result": None,     # serialized dict once done
            "error": None,
            "owner": owner,
            "started_at": time.time(),
        }
        self._jobs[job_id] = entry

        def on_progress(event: dict) -> None:
            entry["progress"] = event

        async def _run() -> None:
            try:
                service = LorekeeperService(llm)
                result = await service.run(
                    recap_md, owner=owner, session_label=session_label, progress=on_progress
                )
                entry["result"] = serialize_result(result)
                entry["status"] = "done"
            except asyncio.CancelledError:
                entry["status"] = "cancelled"
                raise
            except Exception as e:
                logger.error("Lorekeeper job %s failed: %s", job_id, e, exc_info=True)
                entry["error"] = str(e)
                entry["status"] = "error"

        entry["task"] = asyncio.create_task(_run())
        return {"job_id": job_id, "status": "running"}

    def get(self, job_id: str) -> Optional[dict]:
        return self._jobs.get(job_id)

    def get_status(self, job_id: str) -> Optional[dict]:
        entry = self._jobs.get(job_id)
        if entry is None:
            return None
        return {
            "status": entry["status"],
            "progress": entry["progress"],
            "started_at": entry["started_at"],
        }

    def get_result(self, job_id: str) -> Optional[dict]:
        entry = self._jobs.get(job_id)
        if entry is None:
            return None
        return {"status": entry["status"], "result": entry["result"], "error": entry["error"]}

    def cancel(self, job_id: str) -> bool:
        entry = self._jobs.get(job_id)
        if entry is None:
            return False
        task = entry.get("task")
        if task and not task.done():
            task.cancel()
            return True
        return False

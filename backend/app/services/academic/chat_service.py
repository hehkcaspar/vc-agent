"""Background job execution for scholar chat sessions."""
from __future__ import annotations

import asyncio
import logging
import uuid as _uuid

from sqlalchemy import select, update
from openai import OpenAIError

from app.academic_database import AcademicAsyncSessionLocal
from app.academic_models import AcademicChatJob, AcademicChatMessage, AcademicChatSession
from app.config import settings
from app.datetime_support import utc_now
from app.services.job_tasks import TERMINAL_JOB_STATUSES, mark_job_cancelled

from .scholar_chat import send_chat_turn

logger = logging.getLogger(__name__)


async def _set_job_status_if_not_terminal(db, job_id: str, **values) -> None:
    """SQL-level guard: only write if status is still non-terminal.

    Race-proof against the cancel endpoint flipping status to ``cancelled``
    on a separate session: a stale in-memory ``job`` won't clobber it.
    """
    await db.execute(
        update(AcademicChatJob)
        .where(AcademicChatJob.id == job_id)
        .where(AcademicChatJob.status.notin_(TERMINAL_JOB_STATUSES))
        .values(**values)
    )
    await db.commit()


async def run_chat_job(job_id: str) -> None:
    try:
        async with AcademicAsyncSessionLocal() as db:
            job = await db.get(AcademicChatJob, job_id)
            if not job:
                return

            job.status = "running"
            job.step_detail = "Scholar chat working..."
            await db.commit()

            session = await db.get(AcademicChatSession, job.session_id)
            if not session:
                await _set_job_status_if_not_terminal(
                    db, job_id, status="failed", error_message="session not found"
                )
                return

            user_msg = (
                await db.get(AcademicChatMessage, job.user_message_id)
                if job.user_message_id else None
            )
            if user_msg is None:
                await _set_job_status_if_not_terminal(
                    db, job_id, status="failed", error_message="user message not found"
                )
                return

            history_rows = (await db.execute(
                select(AcademicChatMessage)
                .where(
                    AcademicChatMessage.session_id == session.id,
                    AcademicChatMessage.created_at <= user_msg.created_at,
                    AcademicChatMessage.id != user_msg.id,
                    AcademicChatMessage.role.in_(("user", "assistant")),
                )
                .order_by(AcademicChatMessage.created_at.desc())
                .limit(settings.CHAT_MAX_HISTORY_MESSAGES)
            )).scalars().all()
            history = [(message.role, message.content) for message in reversed(history_rows)]
            now = utc_now()
            previous_response_id = None
            if session.last_response_at and (
                now - session.last_response_at
            ).days < settings.AZURE_OPENAI_RESPONSE_TTL_DAYS:
                previous_response_id = session.last_response_id
            try:
                reply, new_response_id = await send_chat_turn(
                    scholar_id=job.scholar_id, user_message=user_msg.content,
                    previous_response_id=previous_response_id, history=history,
                )
            except Exception as e:
                error = "Azure OpenAI request failed." if isinstance(e, OpenAIError) else str(e)
                logger.warning("Scholar chat job %s failed (%s)", job_id, type(e).__name__)
                await _set_job_status_if_not_terminal(
                    db, job_id, status="failed", error_message=error
                )
                return

            assistant_msg = AcademicChatMessage(
                id=str(_uuid.uuid4()),
                session_id=job.session_id,
                role="assistant",
                content=reply or "(no reply)",
            )
            db.add(assistant_msg)
            session.last_response_id = new_response_id
            session.last_response_at = utc_now() if new_response_id else None
            await db.flush()

            await _set_job_status_if_not_terminal(
                db, job_id,
                status="succeeded",
                assistant_message_id=assistant_msg.id,
                agent_run_id=new_response_id,
                step_detail=None,
            )
    except asyncio.CancelledError:
        await mark_job_cancelled(AcademicAsyncSessionLocal, AcademicChatJob, job_id)
        raise

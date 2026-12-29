"""Runs the agent inside a saved conversation, and records what each question cost."""

import logging
import uuid
from collections.abc import Iterator
from dataclasses import asdict

from sqlalchemy import select
from sqlalchemy.orm import Session

from copilot_core.agent import Answer, Event, Trace, answer_question
from copilot_core.embeddings import Embedder
from copilot_core.llm import LLM
from copilot_core.models import Conversation, Message, QueryTrace, Repo

logger = logging.getLogger(__name__)

HISTORY_MESSAGES = 6


def ask(
    session: Session,
    repo: Repo,
    conversation: Conversation,
    question: str,
    *,
    llm: LLM,
    embedder: Embedder | None,
) -> Iterator[Event]:
    recent = session.scalars(
        select(Message)
        .where(Message.conversation_id == conversation.id)
        .order_by(Message.created_at.desc())
        .limit(HISTORY_MESSAGES)
    ).all()
    history = [(message.role, message.content) for message in reversed(recent)]
    asked = Message(conversation_id=conversation.id, role="user", content=question)
    session.add(asked)
    session.commit()

    trace = Trace()
    error: str | None = None
    try:
        for event in answer_question(
            session, repo, question, llm=llm, embedder=embedder, trace=trace, history=history
        ):
            if isinstance(event, Answer):
                session.add(_answer_message(conversation, event))
                session.commit()
            yield event
    except GeneratorExit:
        error = "The client disconnected"
        raise
    except Exception as exc:
        error = f"{type(exc).__name__}: {exc}"[:1000]
        raise
    finally:
        session.rollback()
        _save_trace(session, asked.id, trace, error)


def save_exchange(
    session: Session, conversation: Conversation, question: str, answer: Answer
) -> None:
    """Record a question that was answered from the cache, so follow-ups still have context."""
    session.add(Message(conversation_id=conversation.id, role="user", content=question))
    session.commit()  # separately, because messages are ordered by time
    session.add(_answer_message(conversation, answer))
    session.commit()


def _answer_message(conversation: Conversation, answer: Answer) -> Message:
    return Message(
        conversation_id=conversation.id,
        role="assistant",
        content=answer.text,
        citations=[asdict(citation) for citation in answer.citations],
    )


def _save_trace(session: Session, message_id: uuid.UUID, trace: Trace, error: str | None) -> None:
    session.add(QueryTrace(message_id=message_id, error=error, **asdict(trace)))
    session.commit()
    logger.info(
        "Answered in %d ms: %d tool calls, %d + %d tokens%s",
        trace.latency_ms,
        len(trace.tool_calls),
        trace.prompt_tokens,
        trace.completion_tokens,
        f", failed with {error}" if error else "",
    )

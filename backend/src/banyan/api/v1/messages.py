"""Feedback on an answer, re-answering (design §6.3), stopping and retrying one (design §9)."""

import uuid

from fastapi import APIRouter, status
from sse_starlette import EventSourceResponse

from banyan.api import sse
from banyan.api.deps import AnswerRuntime, Session
from banyan.api.schemas import FeedbackIn, MessageOut
from banyan.models import Feedback
from banyan.services import answers, feedback

router = APIRouter(tags=["feedback"])


@router.post(
    "/messages/{message_id}/feedback",
    response_model=MessageOut,
    responses={
        200: {
            "content": {"text/event-stream": {}},
            "description": "The answer as JSON, or the new answer's SSE (wrong/incomplete)",
        },
        409: {"description": "the answer was already answered again, or one is streaming"},
    },
)
async def give_feedback(
    message_id: uuid.UUID, body: FeedbackIn, s: Session, rt: AnswerRuntime
) -> MessageOut | EventSourceResponse:
    """good / wrong / incomplete. Wrong and incomplete answer again (force_llm) unless
    `reanswer` is false; the new answer supersedes this one when it commits."""
    verdict = Feedback(body.feedback)
    message = await feedback.record_feedback(s, message_id, verdict, body.note)
    if verdict == Feedback.GOOD or not body.reanswer:
        await s.commit()
        await s.refresh(message)
        return MessageOut.model_validate(message)
    # start_reanswer commits the verdict with the new answer's placeholder, or raises.
    inp = await answers.start_reanswer(s, message_id, rt)
    return sse.stream(answers.stream_answer(inp, rt))


@router.post("/messages/{message_id}/stop", status_code=status.HTTP_204_NO_CONTENT)
async def stop_answer(message_id: uuid.UUID, s: Session, rt: AnswerRuntime) -> None:
    """Stops an answer that is being written: nothing of it is kept. Leaving the page does not
    stop it. An answer that already ended is left as it is."""
    await answers.stop(s, message_id, rt)


@router.post(
    "/messages/{message_id}/retry",
    response_class=EventSourceResponse,
    responses={
        200: {"content": {"text/event-stream": {}}, "description": "path, token…, done (or error)"},
        409: {
            "description": "the answer was not stopped or failed, its question was answered "
            "since, the branch is closed, or an answer is streaming on it"
        },
    },
)
async def retry_answer(message_id: uuid.UUID, s: Session, rt: AnswerRuntime) -> EventSourceResponse:
    """Answers again the question whose answer was stopped or failed; the question is not
    written a second time."""
    inp = await answers.start_retry(s, message_id, rt)
    return sse.stream(answers.stream_answer(inp, rt))

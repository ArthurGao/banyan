"""The AI that answers (client edition, design §14, C5): which signed-in CLI, chosen in Settings.
The server edition has no choice (its roles file decides): 404 `not_supported`."""

from dataclasses import asdict

from fastapi import APIRouter, Request

from banyan.api.schemas import LlmChoiceIn, LlmChoiceOut
from banyan.errors import NotSupported
from banyan.services.llm_choice import LlmChoiceView, LlmChooser

router = APIRouter(prefix="/settings/llm", tags=["settings"])


def _chooser(request: Request) -> LlmChooser:
    chooser: LlmChooser | None = request.app.state.llm_choice
    if chooser is None:
        raise NotSupported("the AI is chosen in the roles file on this deployment")
    return chooser


def _out(view: LlmChoiceView) -> LlmChoiceOut:
    return LlmChoiceOut.model_validate(asdict(view))


@router.get("")
async def get_llm_choice(request: Request) -> LlmChoiceOut:
    return _out(await _chooser(request).view())


@router.put("", responses={409: {"description": "gemini_warning_not_accepted or cli_not_ready"}})
async def put_llm_choice(body: LlmChoiceIn, request: Request) -> LlmChoiceOut:
    view = await _chooser(request).choose(
        body.cli, accept_gemini_warning=body.accept_gemini_warning
    )
    return _out(view)

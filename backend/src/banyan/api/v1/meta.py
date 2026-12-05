"""What this deployment can do, for the frontend to show or hide features (design §14)."""

from fastapi import APIRouter, Request

from banyan.api.schemas import MetaOut
from banyan.steward.client import MemoryEditor

router = APIRouter(tags=["system"])


@router.get("/meta")
async def meta(request: Request) -> MetaOut:
    state = request.app.state
    return MetaOut(
        edition=state.settings.edition,
        memory_editing=isinstance(state.steward, MemoryEditor),
        web_search=state.web is not None,
        llm_choice=state.llm_choice is not None,
        chat_import_enabled=state.settings.chat_import_enabled,
    )

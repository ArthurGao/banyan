"""`/v1`: every route here requires the API token (api/deps.py)."""

from fastapi import APIRouter, Depends

from banyan.api.deps import require_token
from banyan.api.v1 import (
    branches,
    chat_imports,
    exports,
    imports,
    memory,
    messages,
    meta,
    nodes,
    projects,
    runs,
    settings_llm,
    topics,
)

router = APIRouter(prefix="/v1", dependencies=[Depends(require_token)])
router.include_router(topics.router)
router.include_router(projects.router)
router.include_router(nodes.router)
router.include_router(branches.router)
router.include_router(runs.router)
router.include_router(exports.router)
router.include_router(imports.router)
router.include_router(chat_imports.router)
router.include_router(messages.router)
router.include_router(memory.router)
router.include_router(meta.router)
router.include_router(settings_llm.router)

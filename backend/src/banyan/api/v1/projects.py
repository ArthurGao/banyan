import uuid

from fastapi import APIRouter, Response, status

from banyan.api.deps import Session
from banyan.api.schemas import ProjectIn, ProjectOut
from banyan.services import projects

router = APIRouter(prefix="/projects", tags=["projects"])


@router.post("", status_code=status.HTTP_201_CREATED)
async def create_project(body: ProjectIn, s: Session) -> ProjectOut:
    return ProjectOut.model_validate(await projects.create_project(s, title=body.title))


@router.get("")
async def list_projects(s: Session) -> list[ProjectOut]:
    """Oldest first."""
    return [ProjectOut.model_validate(p) for p in await projects.list_projects(s)]


@router.patch("/{project_id}")
async def rename_project(project_id: uuid.UUID, body: ProjectIn, s: Session) -> ProjectOut:
    return ProjectOut.model_validate(await projects.rename_project(s, project_id, body.title))


@router.delete("/{project_id}", status_code=status.HTTP_204_NO_CONTENT)
async def delete_project(project_id: uuid.UUID, s: Session) -> Response:
    """Deletes the project; its topics stay, in no project."""
    await projects.delete_project(s, project_id)
    return Response(status_code=status.HTTP_204_NO_CONTENT)

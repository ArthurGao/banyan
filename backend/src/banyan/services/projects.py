"""Projects: a group of topics (design §4, 2026-12-03). Deleting one keeps its topics, ungrouped."""

import uuid

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from banyan.errors import Unprocessable
from banyan.models import Project
from banyan.services.lookup import get_or_404


async def create_project(s: AsyncSession, *, title: str) -> Project:
    project = Project(title=title)
    s.add(project)
    await s.commit()
    return project


async def list_projects(s: AsyncSession) -> list[Project]:
    """Oldest first: the order the learner made them in."""
    return list(await s.scalars(select(Project).order_by(Project.created_at, Project.id)))


async def rename_project(s: AsyncSession, project_id: uuid.UUID, title: str) -> Project:
    project = await get_or_404(s, Project, project_id)
    project.title = title
    await s.commit()
    return project


async def delete_project(s: AsyncSession, project_id: uuid.UUID) -> None:
    """Its topics stay, in no project: the database clears their key (ON DELETE SET NULL)."""
    await s.delete(await get_or_404(s, Project, project_id))
    await s.commit()


async def check_project(s: AsyncSession, project_id: uuid.UUID | None) -> None:
    """A topic may be put only in a project that exists: 422, where the foreign key would fail
    the request with a 500."""
    if project_id is not None and await s.get(Project, project_id) is None:
        raise Unprocessable(f"project {project_id} not found")

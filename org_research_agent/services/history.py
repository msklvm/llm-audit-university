"""Чтение сохранённой истории исследований."""

from __future__ import annotations

from sqlalchemy.orm import sessionmaker

from org_research_agent.storage.database import (
    ModelResponse, Organization, Research, ResearchRun, SourceMaterial, make_engine
)


def list_runs(limit: int = 20) -> list[dict[str, str | int]]:
    Session = sessionmaker(bind=make_engine())
    with Session() as session:
        rows = (
            session.query(ResearchRun, Research, Organization)
            .join(Research, ResearchRun.research_id == Research.id)
            .join(Organization, ResearchRun.organization_id == Organization.id)
            .order_by(ResearchRun.id.desc())
            .limit(max(1, min(limit, 200)))
            .all()
        )
        result = []
        for run, research, organization in rows:
            target_ids = run.target_organizations or [run.organization_id]
            target_orgs = session.query(Organization).filter(Organization.id.in_(target_ids)).all()
            result.append({
                "run_id": run.id,
                "research_id": research.id,
                "organization": ", ".join(item.short_name for item in target_orgs) or organization.short_name,
                "question": research.question,
                "mode": research.mode,
                "status": run.status,
                "created_at": run.created_at.isoformat() if run.created_at else "",
            })
        return result


def get_run(run_id: int) -> dict:
    Session = sessionmaker(bind=make_engine())
    with Session() as session:
        run = session.get(ResearchRun, run_id)
        if run is None:
            raise ValueError(f"Не найден запуск {run_id}")
        research = session.get(Research, run.research_id)
        target_ids = run.target_organizations or [run.organization_id]
        target_orgs = session.query(Organization).filter(Organization.id.in_(target_ids)).all()
        organization_name = ", ".join(item.name for item in target_orgs)
        short_names = ", ".join(item.short_name for item in target_orgs)
        responses = session.query(ModelResponse).filter_by(run_id=run_id).order_by(ModelResponse.id).all()
        materials = session.query(SourceMaterial).filter(SourceMaterial.organization_id.in_(target_ids)).all()
        return {
            "run_id": run.id,
            "research_id": research.id,
            "organization": organization_name,
            "short_name": short_names,
            "organization_ids": target_ids,
            "question": research.question,
            "mode": research.mode,
            "dimensions": research.dimensions,
            "status": run.status,
            "responses": [
                {
                    "id": response.id,
                    "provider": response.provider,
                    "model": response.model,
                    "mode": response.mode,
                    "repeat_number": response.repeat_number,
                    "status": response.status,
                    "original_text": response.original_text,
                    "sources": response.sources,
                    "parameters": response.request_parameters,
                    "error": response.error_message,
                }
                for response in responses
            ],
            "official_materials": [
                {
                    "title": material.title,
                    "organization_id": material.organization_id,
                    "url": material.url,
                    "type": material.material_type,
                    "text": material.extracted_text,
                    "published_at": material.published_at,
                    "collected_at": material.collected_at.isoformat() if material.collected_at else "",
                    "status": material.status,
                }
                for material in materials
            ],
        }

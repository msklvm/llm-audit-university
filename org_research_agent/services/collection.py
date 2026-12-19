"""Сценарий сбора и сохранения официальных материалов организации."""

from org_research_agent.collectors.official_site import OfficialSiteCollector
from org_research_agent.config import load_yaml_catalog
from org_research_agent.storage.database import Organization, SourceMaterial, make_engine
from sqlalchemy.orm import sessionmaker


def collect_organization(organization_id: str, max_pages: int = 100) -> tuple[str | None, int, str | None]:
    records = {item["id"]: item for item in load_yaml_catalog("organizations.yaml", "organizations")}
    if organization_id not in records:
        raise ValueError(f"Неизвестная организация: {organization_id}")
    item = records[organization_id]
    collector = OfficialSiteCollector()
    try:
        result = collector.collect(item["official_site"], item["start_url"], max_pages=max_pages)
    finally:
        collector.close()

    engine = make_engine()
    Session = sessionmaker(bind=engine)
    with Session.begin() as session:
        if session.get(Organization, organization_id) is None:
            session.add(Organization(**{key: item[key] for key in (
                "id", "name", "short_name", "official_site", "start_url", "search_names"
            )}))
        for material in result.materials:
            existing = session.query(SourceMaterial).filter_by(
                organization_id=organization_id, url=material.url
            ).one_or_none()
            values = {
                "title": material.title,
                "material_type": material.material_type,
                "extracted_text": material.text,
                "published_at": material.published_at,
                "dimensions": material.dimensions,
                "status": material.status,
            }
            if existing is None:
                session.add(SourceMaterial(
                    organization_id=organization_id, url=material.url, **values
                ))
            else:
                for key, value in values.items():
                    setattr(existing, key, value)
    return result.start_url, len(result.materials), result.discovery_error

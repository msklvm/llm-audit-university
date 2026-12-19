"""SQLAlchemy-модели прототипа и фабрика соединений."""

from __future__ import annotations

from datetime import datetime
from typing import Any, Optional

from sqlalchemy import JSON, DateTime, ForeignKey, Integer, String, Text, create_engine, func, inspect, text
from sqlalchemy.orm import DeclarativeBase, Mapped, mapped_column, sessionmaker

from org_research_agent.config import load_yaml_catalog, settings


class Base(DeclarativeBase):
    pass


class Organization(Base):
    __tablename__ = "organizations"

    id: Mapped[str] = mapped_column(String(100), primary_key=True)
    name: Mapped[str] = mapped_column(String(500), nullable=False)
    short_name: Mapped[str] = mapped_column(String(200), nullable=False)
    official_site: Mapped[str] = mapped_column(String(1000), nullable=False)
    start_url: Mapped[str] = mapped_column(String(1000), nullable=False)
    search_names: Mapped[list[str]] = mapped_column(JSON, default=list, nullable=False)


class Research(Base):
    __tablename__ = "research"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    question: Mapped[str] = mapped_column(Text, nullable=False)
    mode: Mapped[str] = mapped_column(String(40), nullable=False)
    dimensions: Mapped[list[str]] = mapped_column(JSON, default=list, nullable=False)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())


class ResearchRun(Base):
    __tablename__ = "research_runs"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    research_id: Mapped[int] = mapped_column(ForeignKey("research.id"), nullable=False)
    organization_id: Mapped[str] = mapped_column(ForeignKey("organizations.id"), nullable=False)
    target_organizations: Mapped[list[str]] = mapped_column(JSON, default=list, nullable=False)
    status: Mapped[str] = mapped_column(String(40), default="pending", nullable=False)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())


class ModelResponse(Base):
    __tablename__ = "model_responses"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    run_id: Mapped[int] = mapped_column(ForeignKey("research_runs.id"), nullable=False)
    provider: Mapped[str] = mapped_column(String(80), nullable=False)
    model: Mapped[str] = mapped_column(String(200), nullable=False)
    mode: Mapped[str] = mapped_column(String(40), nullable=False)
    repeat_number: Mapped[int] = mapped_column(Integer, default=1, nullable=False)
    request_parameters: Mapped[dict[str, Any]] = mapped_column(JSON, default=dict, nullable=False)
    status: Mapped[str] = mapped_column(String(40), nullable=False)
    original_text: Mapped[Optional[str]] = mapped_column(Text)
    sources: Mapped[list[dict[str, Any]]] = mapped_column(JSON, default=list, nullable=False)
    sent_at: Mapped[Optional[datetime]] = mapped_column(DateTime(timezone=True))
    received_at: Mapped[Optional[datetime]] = mapped_column(DateTime(timezone=True))
    error_message: Mapped[Optional[str]] = mapped_column(Text)


class SourceMaterial(Base):
    __tablename__ = "source_materials"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    organization_id: Mapped[str] = mapped_column(ForeignKey("organizations.id"), nullable=False)
    title: Mapped[Optional[str]] = mapped_column(String(1000))
    url: Mapped[str] = mapped_column(String(2000), nullable=False)
    material_type: Mapped[str] = mapped_column(String(20), nullable=False)
    extracted_text: Mapped[str] = mapped_column(Text, default="", nullable=False)
    published_at: Mapped[Optional[str]] = mapped_column(String(100))
    collected_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())
    dimensions: Mapped[list[str]] = mapped_column(JSON, default=list, nullable=False)
    status: Mapped[str] = mapped_column(String(40), nullable=False)


class ResponseSummary(Base):
    __tablename__ = "response_summaries"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    response_id: Mapped[int] = mapped_column(ForeignKey("model_responses.id"), nullable=False)
    summary: Mapped[str] = mapped_column(Text, nullable=False)
    key_points: Mapped[list[str]] = mapped_column(JSON, default=list, nullable=False)
    mentioned_facts: Mapped[list[dict[str, Any]]] = mapped_column(JSON, default=list, nullable=False)
    completeness: Mapped[Optional[str]] = mapped_column(String(100))


class AnalysisReport(Base):
    __tablename__ = "analysis_reports"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    run_id: Mapped[int] = mapped_column(ForeignKey("research_runs.id"), nullable=False)
    analyst_provider: Mapped[str] = mapped_column(String(80), nullable=False)
    analyst_model: Mapped[str] = mapped_column(String(200), nullable=False)
    report_markdown: Mapped[str] = mapped_column(Text, nullable=False)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())


def make_engine():
    url = settings().database_url
    if url.startswith("sqlite"):
        return create_engine(url, connect_args={"check_same_thread": False})
    return create_engine(url, pool_pre_ping=True)


def initialize_database() -> None:
    engine = make_engine()
    Base.metadata.create_all(engine)
    if "target_organizations" not in {column["name"] for column in inspect(engine).get_columns("research_runs")}:
        with engine.begin() as connection:
            connection.execute(text("ALTER TABLE research_runs ADD COLUMN target_organizations JSON"))
    Session = sessionmaker(bind=engine)
    with Session.begin() as session:
        for item in load_yaml_catalog("organizations.yaml", "organizations"):
            if session.get(Organization, item["id"]) is None:
                session.add(Organization(**{key: item[key] for key in (
                    "id", "name", "short_name", "official_site", "start_url", "search_names"
                )}))

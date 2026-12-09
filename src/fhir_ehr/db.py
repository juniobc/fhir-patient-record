"""Persistence: three tables.

* ``fhir_resource``        - current version of every resource (one row per logical id)
* ``fhir_resource_history``- every version ever written (vread / history)
* ``fhir_search_index``    - extracted search parameters (token/string/date/reference/...)

The JSON document is the source of truth; the index is derived and rebuilt on every write.
"""

from __future__ import annotations

from collections.abc import Iterator
from datetime import datetime
from typing import Any

from sqlalchemy import (
    JSON,
    BigInteger,
    Boolean,
    DateTime,
    Float,
    Index,
    Integer,
    String,
    create_engine,
    event,
)
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.engine import Engine
from sqlalchemy.orm import DeclarativeBase, Mapped, Session, mapped_column, sessionmaker
from sqlalchemy.pool import StaticPool

JsonType = JSON().with_variant(JSONB(), "postgresql")
BigIntPk = BigInteger().with_variant(Integer(), "sqlite")


class Base(DeclarativeBase):
    pass


class ResourceRow(Base):
    __tablename__ = "fhir_resource"

    resource_type: Mapped[str] = mapped_column(String(64), primary_key=True)
    id: Mapped[str] = mapped_column(String(64), primary_key=True)
    version_id: Mapped[int] = mapped_column(Integer, nullable=False)
    last_updated: Mapped[datetime] = mapped_column(DateTime, nullable=False)
    deleted: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False)
    #: id of the Patient whose compartment this resource belongs to (None if none)
    patient_id: Mapped[str | None] = mapped_column(String(64), nullable=True)
    data: Mapped[dict[str, Any] | None] = mapped_column(JsonType, nullable=True)

    __table_args__ = (
        Index("ix_fhir_resource_patient", "patient_id", "resource_type"),
        Index("ix_fhir_resource_updated", "resource_type", "last_updated"),
    )


class HistoryRow(Base):
    __tablename__ = "fhir_resource_history"

    resource_type: Mapped[str] = mapped_column(String(64), primary_key=True)
    id: Mapped[str] = mapped_column(String(64), primary_key=True)
    version_id: Mapped[int] = mapped_column(Integer, primary_key=True)
    method: Mapped[str] = mapped_column(String(8), nullable=False)
    last_updated: Mapped[datetime] = mapped_column(DateTime, nullable=False)
    data: Mapped[dict[str, Any] | None] = mapped_column(JsonType, nullable=True)

    __table_args__ = (Index("ix_fhir_history_time", "resource_type", "last_updated"),)


class SearchIndexRow(Base):
    __tablename__ = "fhir_search_index"

    pk: Mapped[int] = mapped_column(BigIntPk, primary_key=True, autoincrement=True)
    resource_type: Mapped[str] = mapped_column(String(64), nullable=False)
    resource_id: Mapped[str] = mapped_column(String(64), nullable=False)
    param: Mapped[str] = mapped_column(String(64), nullable=False)
    system: Mapped[str | None] = mapped_column(String(256))
    code: Mapped[str | None] = mapped_column(String(256))
    text: Mapped[str | None] = mapped_column(String(1024))
    text_norm: Mapped[str | None] = mapped_column(String(1024))
    date_low: Mapped[datetime | None] = mapped_column(DateTime)
    date_high: Mapped[datetime | None] = mapped_column(DateTime)
    num: Mapped[float | None] = mapped_column(Float)
    ref_type: Mapped[str | None] = mapped_column(String(64))
    ref_id: Mapped[str | None] = mapped_column(String(64))

    __table_args__ = (
        Index("ix_si_owner", "resource_type", "resource_id"),
        Index("ix_si_token", "resource_type", "param", "code"),
        Index("ix_si_string", "resource_type", "param", "text_norm"),
        Index("ix_si_date", "resource_type", "param", "date_low", "date_high"),
        Index("ix_si_num", "resource_type", "param", "num"),
        Index("ix_si_ref", "resource_type", "param", "ref_id"),
        Index("ix_si_revref", "ref_type", "ref_id"),
    )


def make_engine(url: str) -> Engine:
    if url.startswith("sqlite"):
        kwargs: dict[str, Any] = {"connect_args": {"check_same_thread": False}}
        if ":memory:" in url or url.endswith("://") or url.endswith("///"):
            kwargs["poolclass"] = StaticPool
        engine = create_engine(url, **kwargs)

        @event.listens_for(engine, "connect")
        def _pragmas(dbapi_conn: Any, _rec: Any) -> None:
            cur = dbapi_conn.cursor()
            cur.execute("PRAGMA foreign_keys=ON")
            cur.close()

        return engine
    return create_engine(url, pool_pre_ping=True)


def make_session_factory(engine: Engine) -> sessionmaker[Session]:
    return sessionmaker(engine, expire_on_commit=False, future=True)


def create_schema(engine: Engine) -> None:
    Base.metadata.create_all(engine)


def session_scope(factory: sessionmaker[Session]) -> Iterator[Session]:
    session = factory()
    try:
        yield session
        session.commit()
    except Exception:
        session.rollback()
        raise
    finally:
        session.close()

import datetime as dt
import logging
import time

from sqlalchemy import Boolean, DateTime, Float, Integer, String, Text, create_engine
from sqlalchemy.engine import make_url
from sqlalchemy.exc import OperationalError
from sqlalchemy.orm import DeclarativeBase, Mapped, mapped_column, sessionmaker

from . import config

log = logging.getLogger("db")


def _engine_options(database_url):
    url = make_url(database_url)
    options = {"pool_pre_ping": True}
    if url.get_backend_name() == "postgresql":
        args = {"connect_timeout": 10, "keepalives": 1,
                "keepalives_idle": 30, "keepalives_interval": 10, "keepalives_count": 3}
        host = url.host or ""
        if host.endswith((".supabase.com", ".supabase.co")) and "sslmode" not in url.query:
            args["sslmode"] = "require"
        options.update(connect_args=args, pool_recycle=300, pool_size=2, max_overflow=2)
    return options


engine = create_engine(config.DATABASE_URL, **_engine_options(config.DATABASE_URL))
Session = sessionmaker(engine, expire_on_commit=False)


class Base(DeclarativeBase):
    pass


class Job(Base):
    """One listing. `status` is the pipeline state:
    new -> matched | skipped -> drafted -> applied | manual_pending | failed
    (or rejected at any point by you)."""

    __tablename__ = "jobs"

    id: Mapped[str] = mapped_column(String(40), primary_key=True)  # sha1 of source+url
    source: Mapped[str] = mapped_column(String(30))
    title: Mapped[str] = mapped_column(String(300))
    company: Mapped[str] = mapped_column(String(200), default="")
    location: Mapped[str] = mapped_column(String(200), default="")
    url: Mapped[str] = mapped_column(Text)
    description: Mapped[str] = mapped_column(Text, default="")
    posted_at: Mapped[dt.datetime] = mapped_column(DateTime)
    status: Mapped[str] = mapped_column(String(20), default="new", index=True)
    score: Mapped[float | None] = mapped_column(Float, nullable=True)
    reasons: Mapped[str] = mapped_column(Text, default="")
    red_flags: Mapped[str] = mapped_column(Text, default="")
    cover_letter: Mapped[str] = mapped_column(Text, default="")
    note: Mapped[str] = mapped_column(Text, default="")
    created_at: Mapped[dt.datetime] = mapped_column(DateTime, default=dt.datetime.utcnow)
    applied_at: Mapped[dt.datetime | None] = mapped_column(DateTime, nullable=True)
    # from matcher (Gemini)
    location_fit: Mapped[str] = mapped_column(String(30), default="")   # global_remote | eu_remote | ...
    timezone_fit: Mapped[str] = mapped_column(String(30), default="")   # good_for_ist | possible_async | ...


class Company(Base):
    """A target company imported from your xlsx. We poll its job board for new roles."""

    __tablename__ = "companies"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    name: Mapped[str] = mapped_column(String(200), unique=True)
    careers_url: Mapped[str] = mapped_column(Text, default="")
    website: Mapped[str] = mapped_column(Text, default="")
    ats: Mapped[str] = mapped_column(String(20), default="")
    slug: Mapped[str] = mapped_column(String(120), default="")
    keywords: Mapped[str] = mapped_column(Text, default="")
    active: Mapped[bool] = mapped_column(Boolean, default=True)
    remote_scope: Mapped[str] = mapped_column(String(80), default="")  # GLOBAL | EU / EEA | ...
    discovered_at: Mapped[dt.datetime | None] = mapped_column(DateTime, nullable=True)
    discovered_via: Mapped[str] = mapped_column(String(20), default="")
    last_checked: Mapped[dt.datetime | None] = mapped_column(DateTime, nullable=True)
    last_error: Mapped[str] = mapped_column(Text, default="")


def init_db() -> None:
    # create_all is idempotent; retry only startup, never replay job transactions.
    for attempt in range(3):
        try:
            Base.metadata.create_all(engine)
            return
        except OperationalError as exc:
            message = str(exc.orig).lower()
            transient = exc.connection_invalidated or any(marker in message for marker in (
                "server closed the connection", "ssl connection has been closed",
                "connection reset", "connection timed out", "timeout expired",
                "could not connect to server", "connection refused",
            ))
            if not transient or attempt == 2:
                raise
            engine.dispose()
            delay = 2 ** (attempt + 1)
            log.warning("Database startup connection interrupted; retry %d/2 in %ds", attempt + 1, delay)
            time.sleep(delay)
from sqlalchemy import create_engine, Column, String, JSON
from sqlalchemy.ext.declarative import declarative_base
from sqlalchemy.orm import sessionmaker

engine = create_engine(
    "sqlite:///career.db",
    connect_args={"check_same_thread": False}
)

SessionLocal = sessionmaker(bind=engine)
Base = declarative_base()


class Profile(Base):
    __tablename__ = "profiles"

    email    = Column(String, primary_key=True)
    github   = Column(String)
    linkedin = Column(String)
    skills   = Column(JSON)
    github_langs   = Column(JSON)
    sent_job_keys  = Column(JSON, default=list)
    last_sent      = Column(String)
    created_at     = Column(String)


Base.metadata.create_all(engine)


def _run_migrations():
    """Auto-apply ALTER TABLE for any new columns added after initial DB creation."""
    import sqlite3
    conn = sqlite3.connect("career.db")
    cur = conn.cursor()
    existing = {row[1] for row in cur.execute("PRAGMA table_info(profiles)").fetchall()}
    new_cols = [
        ("sent_job_keys", "TEXT", "NULL"),
        ("last_sent",     "TEXT", "NULL"),
        ("created_at",    "TEXT", "NULL"),
    ]
    for colname, coltype, default in new_cols:
        if colname not in existing:
            cur.execute(f"ALTER TABLE profiles ADD COLUMN {colname} {coltype} DEFAULT {default}")
            print(f"[DB] Migrated: added column {colname}")
    conn.commit()
    conn.close()


_run_migrations()

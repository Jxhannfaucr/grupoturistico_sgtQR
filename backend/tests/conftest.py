"""PostgreSQL real efímero, por socket privado. Nunca usa backend/.env."""
import os
import tempfile
from pathlib import Path
import pgserver
import pytest

os.environ["PYTHON_DOTENV_DISABLED"] = "1"
for key in ("DB_HOST", "DB_USER", "DB_PASSWORD", "DB_NAME", "DB_PORT", "RESEND_API_KEY", "EMAIL_FROM"):
    os.environ[key] = ""
os.environ["SECRET_KEY"] = "isolated-tests-only-not-a-production-secret"
TEST_DIR = Path(tempfile.mkdtemp(prefix="sgtqr-isolated-", dir="/private/tmp"))
SERVER = pgserver.get_server(TEST_DIR, cleanup_mode="delete")
os.environ["DATABASE_URL"] = SERVER.get_uri()
assert str(TEST_DIR) in os.environ["DATABASE_URL"], "Las pruebas requieren el socket privado recién creado"

from sqlalchemy import text
from sqlalchemy.orm import sessionmaker
from app.database import Base, engine

Session = sessionmaker(bind=engine, autoflush=False)

@pytest.fixture(autouse=True)
def clean_db():
    Base.metadata.drop_all(engine)
    Base.metadata.create_all(engine)
    yield

@pytest.fixture
def db():
    with Session() as session:
        yield session
        session.rollback()

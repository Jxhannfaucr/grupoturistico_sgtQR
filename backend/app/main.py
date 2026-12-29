from fastapi import FastAPI, Depends
from app.core.errors import install_error_handlers
from fastapi.middleware.cors import CORSMiddleware

from app.routes.auth import router as auth_router
from app.routes.viajes import router as viajes_router
from app.routes.buses import router as buses_router
from app.routes.token import router as token_router
from app.routes.ticket import router as ticket_router
from app.routes.abonos import router as abonos_router
from app.routes.stats import router as stats_router
from app.routes.usuarios import router as usuarios_router
from app.routes.roles import router as roles_router
from app.routes import dashboard

from sqlalchemy.orm import Session
from sqlalchemy import text
from app.database import get_db

from app.models import rol, usuarios

app = FastAPI(
    title="Grupo Turistico SGT-QR",
    description="API para el Grupo Turistico SGT-QR",
    version="1.0.0",
)

install_error_handlers(app)

app.add_middleware(
    CORSMiddleware,
    allow_origins=["*"],  # TODO: restringir al dominio del frontend en producción
    allow_credentials=True,
    allow_methods=["*"],
    allow_headers=["*"],
)

app.include_router(auth_router, prefix="/api")
app.include_router(viajes_router, prefix="/api")
app.include_router(buses_router, prefix="/api")
app.include_router(token_router, prefix="/api")
app.include_router(ticket_router, prefix="/api")
app.include_router(abonos_router, prefix="/api")
app.include_router(stats_router, prefix="/api")
app.include_router(usuarios_router, prefix="/api")
app.include_router(roles_router, prefix="/api")
app.include_router(dashboard.router, prefix="/api")

@app.get("/")
def health_check():
    return {"status": "Backend SGT-QR operando correctamente"}


@app.get("/health/db")
def health_db():
    """Comprueba conexión a Postgres (sin exponer credenciales)."""
    import os

    from sqlalchemy import text
    from sqlalchemy.exc import OperationalError

    from app.database import engine

    host = os.getenv("DB_HOST", "desde DATABASE_URL")
    try:
        with engine.connect() as conn:
            conn.execute(text("SELECT 1"))
        return {"database": "ok"}
    except OperationalError as e:
        return {"database": "error", "detail": "Base de datos no disponible."}

@app.get("/health", tags=["mantenimiento"])
def health_check(db: Session = Depends(get_db)):
    try:
        # Consulta ultraligera para despertar y mantener activo el Session Pooler
        db.execute(text("SELECT 1"))
        return {"status": "online", "database": "activa"}
    except Exception as e:
        return {"status": "error", "detalle": "Servicio no disponible."}

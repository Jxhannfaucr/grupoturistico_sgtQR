from datetime import datetime, timezone
from sqlalchemy import Column, Integer, String, Text, DateTime, ForeignKey, Boolean, UniqueConstraint
from sqlalchemy.dialects.postgresql import JSONB
from app.database import Base


class InventarioEvento(Base):
    __tablename__ = "inventario_eventos"
    id = Column(Integer, primary_key=True)
    viaje_id = Column(Integer, ForeignKey("viajes.id"), nullable=False)
    token_id = Column(Integer, ForeignKey("tokens.id"))
    plan_id = Column(Integer, ForeignKey("abono_planes.id"))
    actor_id = Column(Integer, ForeignKey("usuarios.id"), nullable=True)
    accion = Column(String(40), nullable=False)
    motivo = Column(Text, nullable=False)
    datos = Column(JSONB, nullable=False, default=dict)
    creado_en = Column(DateTime(timezone=True), default=lambda: datetime.now(timezone.utc), nullable=False)


class EmisionOperacion(Base):
    __tablename__ = "emision_operaciones"
    __table_args__ = (UniqueConstraint("token_id", "operacion_id", name="emision_operacion_unica"),)
    id = Column(Integer, primary_key=True)
    token_id = Column(Integer, ForeignKey("tokens.id"), nullable=False)
    operacion_id = Column(String(80), nullable=False)
    notificacion_reclamada = Column(Boolean, nullable=False, default=False, server_default="false")
    huella = Column(String(64), nullable=False)
    ticket_ids = Column(JSONB, nullable=False)
    creado_en = Column(DateTime(timezone=True), default=lambda: datetime.now(timezone.utc), nullable=False)

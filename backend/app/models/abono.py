# app/models/abono.py
import enum
from sqlalchemy import Column, Integer, String, Float, DateTime, ForeignKey, ForeignKeyConstraint, Boolean, Numeric, Text, UniqueConstraint, CheckConstraint, Enum as SQLEnum
from sqlalchemy.orm import relationship
from datetime import datetime, timezone

from app.database import Base


class EstadoAbonoPlan(str, enum.Enum):
    ACTIVO = "activo"
    COMPLETADO = "completado"
    CANCELADO = "cancelado"


class AbonoPlan(Base):
    """
    Plan de pagos por cuotas para N asientos de un viaje.
    El plan reserva capacidad comercial; su token consume el mismo compromiso.
    """
    __tablename__ = "abono_planes"
    __table_args__ = (CheckConstraint("cantidad_asientos_proyectados > 0", name="abono_cantidad_positiva"),)

    id = Column(Integer, primary_key=True, index=True)
    viaje_id = Column(Integer, ForeignKey("viajes.id"), nullable=False)
    cliente_nombre = Column(String(100), nullable=False)
    telefono = Column(String(30), nullable=True)
    cantidad_asientos_proyectados = Column(Integer, nullable=False)
    precio_total = Column(Float, nullable=False)
    estado = Column(
        SQLEnum(
            EstadoAbonoPlan,
            name="estado_abono_plan",
            values_callable=lambda obj: [e.value for e in obj],
        ),
        default=EstadoAbonoPlan.ACTIVO,
        nullable=False,
    )
    # Se crea al completar el pago o se vincula expresamente durante conciliación.
    token_id = Column(Integer, ForeignKey("tokens.id"), nullable=True, unique=True)
    emision_anticipada_autorizada = Column(Boolean, nullable=False, default=False, server_default="false")
    cancelado_en = Column(DateTime(timezone=True), nullable=True)
    cancelacion_motivo = Column(Text, nullable=True)
    creado_en = Column(DateTime, default=lambda: datetime.now(timezone.utc))

    viaje = relationship("Viaje", back_populates="abonos")
    token = relationship("Token")
    movimientos = relationship(
        "AbonoMovimiento",
        back_populates="plan",
        passive_deletes="all",
        order_by="AbonoMovimiento.fecha",
    )


class AbonoMovimiento(Base):
    __tablename__ = "abono_movimientos"
    __table_args__ = (UniqueConstraint("plan_id", "operacion_id", name="abono_pago_operacion_unica"), UniqueConstraint("id", "plan_id", name="abono_movimiento_id_plan_key"))
    operacion_id = Column(String(80), nullable=True)

    id = Column(Integer, primary_key=True, index=True)
    plan_id = Column(Integer, ForeignKey("abono_planes.id"), nullable=False)
    monto = Column(Float, nullable=False)
    fecha = Column(DateTime, default=lambda: datetime.now(timezone.utc))

    plan = relationship("AbonoPlan", back_populates="movimientos")
    correcciones = relationship("AbonoCorreccion", passive_deletes="all", order_by="AbonoCorreccion.id", lazy="selectin")


class AbonoCorreccion(Base):
    __tablename__ = "abono_correcciones"
    __table_args__ = (
        UniqueConstraint("plan_id", "operacion_id", name="abono_correccion_operacion_unica"),
        ForeignKeyConstraint(["movimiento_id","plan_id"],["abono_movimientos.id","abono_movimientos.plan_id"], name="abono_correccion_pago_plan_fkey"),
        CheckConstraint("monto_anterior >= 0 AND monto_nuevo >= 0", name="abono_correccion_montos_validos"),
    )
    id = Column(Integer, primary_key=True)
    plan_id = Column(Integer, ForeignKey("abono_planes.id"), nullable=False)
    movimiento_id = Column(Integer, nullable=False, index=True)
    monto_anterior = Column(Numeric(16,2), nullable=False)
    monto_nuevo = Column(Numeric(16,2), nullable=False)
    motivo = Column(Text, nullable=False)
    actor_id = Column(Integer, ForeignKey("usuarios.id"), nullable=True)
    operacion_id = Column(String(80), nullable=False)
    creado_en = Column(DateTime(timezone=True), default=lambda: datetime.now(timezone.utc), nullable=False)

from app.services.visibilidad_service import filtro_visible
from app.core.config import ZONA_LOCAL
# app/services/token_service.py
import uuid
from sqlalchemy.orm import Session
from fastapi import HTTPException, status

from app.models.token import Token
from app.models.viaje import Viaje
from app.models.asiento import Asiento
from app.models.ticket import Ticket
from app.models.abono import AbonoPlan, EstadoAbonoPlan
from app.services.capacidad_service import atomic, lock_trip, require_growth, snapshot, audit
from app.schemas.token import TokenCreate, TokenUpdate

from datetime import datetime, timezone


def generar_codigo() -> str:
    """Código de acceso independiente; no se recicla al cancelar."""
    return uuid.uuid4().hex.upper()


def listar_tokens(db: Session, viaje_id: int | None = None, incluir_pasados: bool = False, incluir_cancelados: bool = False) -> list[Token]:
    """Devuelve todos los tokens, ocultando por defecto los de viajes finalizados o cancelados."""
    # Unimos con Viaje para poder evaluar la fecha de salida
    query = db.query(Token).join(Viaje)
    
    if not incluir_cancelados:
        query = query.filter(Token.cancelado_en.is_(None))
    if viaje_id:
        query = query.filter(Token.viaje_id == viaje_id)
        
    if not incluir_pasados:
        query = query.filter(
            Viaje.estado != "cancelado",
            filtro_visible()
        )
        
    return query.order_by(Token.creado_en.desc()).all()


def obtener_token(db: Session, token_id: int) -> Token:
    """Obtiene un token por ID o lanza 404."""
    token = db.query(Token).filter(Token.id == token_id).first()
    if not token:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="Lote (token) no encontrado.",
        )
    return token


def obtener_token_por_codigo(db: Session, codigo: str) -> Token:
    """Obtiene un token por su código único o lanza 404."""
    token = db.query(Token).filter(Token.codigo == codigo).first()
    if not token:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="Código de lote no encontrado.",
        )
    return token


def nuevo_token(db, viaje_id, cantidad, cliente, user_id=None):
    """Helper interno: no valida un segundo compromiso ni confirma transacciones."""
    token = Token(viaje_id=viaje_id, codigo=generar_codigo(),
                  capacidad_total=cantidad, capacidad_usada=0, cliente=cliente, creado_por=user_id)
    db.add(token)
    db.flush()
    return token


@atomic
def crear_token(db: Session, data: TokenCreate, user_id: int | None = None) -> Token:
    trip = lock_trip(db, data.viaje_id)
    require_growth(db, trip, data.capacidad_total)
    token = nuevo_token(db, trip.id, data.capacidad_total, data.cliente, user_id)
    audit(db, trip.id, "crear_lote", "Compra directa/lote", token_id=token.id, cantidad=token.capacidad_total)
    return token


@atomic
def actualizar_token(db: Session, token_id: int, data: TokenUpdate) -> Token:
    initial = obtener_token(db, token_id)
    trip = lock_trip(db, initial.viaje_id)
    token = db.query(Token).filter(Token.id == token_id).populate_existing().with_for_update().one()
    if token.cancelado_en is not None:
        raise HTTPException(409, "El compromiso está cancelado.")
    before = snapshot(db, trip.id)
    if data.capacidad_total is not None:
        if data.capacidad_total != token.capacidad_total and not data.motivo:
            raise HTTPException(422, "Indica el motivo y confirma los derechos que se modifican.")
        used = db.query(Ticket).filter(Ticket.token_id == token.id, Ticket.estado.is_distinct_from("cancelado")).count()
        if used != token.capacidad_usada or data.capacidad_total < used:
            raise HTTPException(409, "El uso del lote requiere conciliación o supera la nueva capacidad.")
        plan = db.query(AbonoPlan).filter(AbonoPlan.token_id == token.id).first()
        if plan and (plan.viaje_id != trip.id or plan.estado == EstadoAbonoPlan.CANCELADO):
            raise HTTPException(409, "El vínculo del lote requiere conciliación administrativa.")
        if plan and data.capacidad_total != plan.cantidad_asientos_proyectados:
            raise HTTPException(409, "La cantidad debe coincidir con el plan vinculado.")
        old = token.capacidad_total
        token.capacidad_total = data.capacidad_total
        db.flush()
        after = snapshot(db, trip.id)
        if after.comprometidos > before.comprometidos and after.comprometidos > after.capacidad:
            raise HTTPException(409, "Capacidad comercial excedida.")
        audit(db, trip.id, "capacidad_lote", data.motivo or "Sin cambio de cantidad", token_id=token.id, anterior=old, nueva=token.capacidad_total)
    return token


@atomic
def eliminar_token(db: Session, token_id: int, motivo="Cancelación definitiva del compromiso") -> None:
    initial = obtener_token(db, token_id)
    lock_trip(db, initial.viaje_id, require_open=False)
    token = db.query(Token).filter(Token.id == token_id).populate_existing().with_for_update().one()
    if token.cancelado_en is not None: return
    if db.query(AbonoPlan).filter(AbonoPlan.token_id == token.id, AbonoPlan.estado != EstadoAbonoPlan.CANCELADO).first():
        raise HTTPException(409, "Cancela el compromiso desde su plan de abono.")
    if db.query(Ticket).filter(Ticket.token_id == token.id, Ticket.estado.is_distinct_from("cancelado")).first():
        raise HTTPException(409, "Primero cancela sus tiquetes vigentes para conservar el historial.")
    token.cancelado_en = datetime.now(timezone.utc)
    token.cancelacion_motivo = motivo
    audit(db, token.viaje_id, "cancelar_lote", motivo, token_id=token.id)


def formatear_token(token: Token) -> dict:
    """Serializa un Token a dict para la respuesta JSON."""
    return {
        "id": token.id,
        "viaje_id": token.viaje_id,
        "codigo": token.codigo,
        "capacidad_total": token.capacidad_total,
        "capacidad_usada": token.capacidad_usada,
        "capacidad_disponible": 0 if token.cancelado_en else token.capacidad_total - token.capacidad_usada,
        "estado": "cancelado" if token.cancelado_en else "activo",
        "cliente": token.cliente,
        "creado_por": token.creado_por,
        "creado_en": token.creado_en.isoformat() if token.creado_en else None,
        "viaje": {
            "id": token.viaje.id,
            "nombre": token.viaje.nombre,
        } if token.viaje else None,
    }

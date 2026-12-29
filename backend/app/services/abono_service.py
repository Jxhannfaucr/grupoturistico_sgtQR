from app.services.pagos_service import total_abonado, monto_efectivo
from app.services.visibilidad_service import filtro_visible, admite_ventas
from app.core.config import ZONA_LOCAL
# app/services/abono_service.py
from sqlalchemy.orm import Session, selectinload
from fastapi import HTTPException, status
from datetime import datetime, timezone

from app.models.abono import AbonoPlan, AbonoMovimiento, AbonoCorreccion, EstadoAbonoPlan
from app.models.viaje import Viaje
from app.models.token import Token
from app.schemas.abono import AbonoPlanCreate, AbonoMovimientoCreate
from app.schemas.token import TokenCreate
from app.services.token_service import nuevo_token
from app.services.capacidad_service import atomic, lock_trip, require_growth, snapshot, audit
from app.models.ticket import Ticket
from decimal import Decimal


def obtener_plan(db: Session, plan_id: int) -> AbonoPlan:
    plan = db.query(AbonoPlan).filter(AbonoPlan.id == plan_id).first()
    if not plan:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="Plan de abono no encontrado.",
        )
    return plan


@atomic
def crear_plan(db: Session, data: AbonoPlanCreate) -> AbonoPlan:
    trip = lock_trip(db, data.viaje_id)
    require_growth(db, trip, data.cantidad_asientos_proyectados)
    plan = AbonoPlan(**data.model_dump(), estado=EstadoAbonoPlan.ACTIVO)
    db.add(plan)
    db.flush()
    audit(db, trip.id, "crear_abono", "Reserva comercial", plan_id=plan.id, cantidad=plan.cantidad_asientos_proyectados)
    return plan


def _total_abonado(plan: AbonoPlan) -> float:
    return float(sum((monto_efectivo(m) for m in plan.movimientos), Decimal(0)))


@atomic
def registrar_pago(db: Session, plan_id: int, data: AbonoMovimientoCreate,
                   user_id: int | None = None) -> tuple[AbonoPlan, Token | None]:
    initial = obtener_plan(db, plan_id)
    lock_trip(db, initial.viaje_id)
    plan = db.query(AbonoPlan).filter(AbonoPlan.id == plan_id).populate_existing().with_for_update().one()
    if data.operacion_id:
        previous = db.query(AbonoMovimiento).filter(AbonoMovimiento.plan_id == plan.id, AbonoMovimiento.operacion_id == data.operacion_id).first()
        if previous:
            if Decimal(str(previous.monto)) != Decimal(str(data.monto)):
                raise HTTPException(409, "La referencia de pago ya se utilizó con otro importe.")
            db.expire(plan, ["movimientos"])
            return plan, db.get(Token, plan.token_id) if plan.token_id and plan.estado == EstadoAbonoPlan.COMPLETADO else None
    if plan.estado != EstadoAbonoPlan.ACTIVO:
        raise HTTPException(409, "El plan no admite nuevos pagos.")
    linked_token = None
    if plan.token_id is not None:
        linked_token = db.query(Token).filter(Token.id == plan.token_id).populate_existing().with_for_update().first()
        if not linked_token or linked_token.cancelado_en or linked_token.viaje_id != plan.viaje_id or linked_token.capacidad_total != plan.cantidad_asientos_proyectados:
            raise HTTPException(409, "El lote vinculado requiere conciliación antes de registrar pagos.")
    # Leer movimientos tras adquirir el bloqueo; no usar una colección previamente cacheada.
    paid = total_abonado(db, plan.id)
    total = Decimal(str(plan.precio_total)); amount = Decimal(str(data.monto))
    if paid + amount > total:
        raise HTTPException(409, "El pago supera el saldo pendiente; requiere conciliación.")
    db.add(AbonoMovimiento(plan_id=plan.id, monto=data.monto, operacion_id=data.operacion_id))
    token = None
    if paid + amount >= total:
        if plan.token_id is not None:
            token = linked_token
        else:
            token = nuevo_token(db, plan.viaje_id, plan.cantidad_asientos_proyectados, plan.cliente_nombre, user_id)
            plan.token_id = token.id
        plan.estado = EstadoAbonoPlan.COMPLETADO
    db.flush()
    db.expire(plan, ["movimientos"])
    audit(db, plan.viaje_id, "pago_abono", "Pago registrado", plan_id=plan.id,
          token_id=plan.token_id, completado=plan.estado == EstadoAbonoPlan.COMPLETADO)
    return plan, token


@atomic
def vincular_lote(db: Session, plan_id: int, token_id: int, motivo: str, *, titularidad_confirmada=False, autorizar_emision_anticipada=False) -> AbonoPlan:
    if not titularidad_confirmada: raise HTTPException(422, "Confirma documentalmente la titularidad de la misma compra.")
    initial = obtener_plan(db, plan_id)
    lock_trip(db, initial.viaje_id)
    plan = db.query(AbonoPlan).filter(AbonoPlan.id == plan_id).populate_existing().with_for_update().one()
    token = db.query(Token).filter(Token.id == token_id).populate_existing().with_for_update().first()
    if plan.estado == EstadoAbonoPlan.CANCELADO or not token or token.cancelado_en or token.viaje_id != plan.viaje_id:
        raise HTTPException(409, "El plan y lote deben estar vigentes y pertenecer al mismo viaje.")
    if plan.token_id is not None and plan.token_id != token.id:
        raise HTTPException(409, "El plan ya tiene otro lote; requiere conciliación específica.")
    if token.capacidad_total != plan.cantidad_asientos_proyectados:
        raise HTTPException(409, "Las cantidades del plan y lote no coinciden.")
    if db.query(AbonoPlan).filter(AbonoPlan.token_id == token.id, AbonoPlan.id != plan.id).first():
        raise HTTPException(409, "El lote ya pertenece a otro plan.")
    plan.token_id = token.id
    plan.emision_anticipada_autorizada = autorizar_emision_anticipada
    audit(db, plan.viaje_id, "vincular_lote", motivo, token_id=token.id, plan_id=plan.id, emision_anticipada=autorizar_emision_anticipada)
    return plan


def listar_planes_por_viaje(
    db: Session,
    viaje_id: int,
    incluir_pasados: bool = False,
    incluir_cancelados: bool = False,
) -> list[AbonoPlan]:
    """Lista los planes de abono de un viaje, ocultando por defecto los de
    viajes ya finalizados/cancelados y los planes cancelados."""
    existe_viaje = db.query(Viaje.id).filter(Viaje.id == viaje_id).first()
    if not existe_viaje:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="Viaje no encontrado.",
        )

    return listar_planes(
        db,
        viaje_id=viaje_id,
        incluir_pasados=incluir_pasados,
        incluir_cancelados=incluir_cancelados,
    )


def listar_planes(
    db: Session,
    viaje_id: int | None = None,
    incluir_pasados: bool = False,
    incluir_cancelados: bool = False,
) -> list[AbonoPlan]:
    """
    Lista los planes de abono, opcionalmente filtrados por viaje.
    Por defecto oculta los de viajes ya finalizados/cancelados (incluir_pasados)
    y, de forma independiente, los planes en estado 'cancelado' (incluir_cancelados):
    un plan cancelado se conserva para auditoría y no aparece en la lista
    operativa; sus pagos históricos se mantienen en los importes registrados.
    """
    query = db.query(AbonoPlan).options(selectinload(AbonoPlan.movimientos)).join(Viaje)

    if viaje_id:
        query = query.filter(AbonoPlan.viaje_id == viaje_id)

    if not incluir_pasados:
        query = query.filter(
            Viaje.estado != "cancelado",
            filtro_visible(),
        )

    if not incluir_cancelados:
        query = query.filter(AbonoPlan.estado != EstadoAbonoPlan.CANCELADO)

    return query.order_by(AbonoPlan.creado_en.desc()).all()


@atomic
def cancelar_plan(db: Session, plan_id: int, motivo="Cancelación definitiva del compromiso") -> AbonoPlan:
    initial = obtener_plan(db, plan_id)
    lock_trip(db, initial.viaje_id, require_open=False)
    plan = db.query(AbonoPlan).filter(AbonoPlan.id == plan_id).populate_existing().with_for_update().one()
    if plan.estado == EstadoAbonoPlan.CANCELADO: return plan
    if plan.token_id is not None:
        token = db.query(Token).filter(Token.id == plan.token_id).populate_existing().with_for_update().one()
        if token.viaje_id != plan.viaje_id:
            raise HTTPException(409, "El vínculo del plan requiere conciliación; no se canceló ningún compromiso.")
        if db.query(Ticket).filter(Ticket.token_id == token.id, Ticket.estado.is_distinct_from("cancelado")).first():
            raise HTTPException(409, "Primero cancela sus tiquetes vigentes; los pagos se conservan.")
        token.cancelado_en = datetime.now(timezone.utc)
        token.cancelacion_motivo = motivo
    plan.estado = EstadoAbonoPlan.CANCELADO
    plan.cancelado_en = datetime.now(timezone.utc)
    plan.cancelacion_motivo = motivo
    audit(db, plan.viaje_id, "cancelar_abono", motivo, plan_id=plan.id, token_id=plan.token_id)
    return plan


def formatear_plan(plan: AbonoPlan) -> dict:
    """Serializa un AbonoPlan a dict, calculando el progreso de pago."""
    abonado = _total_abonado(plan)
    pendiente = max(plan.precio_total - abonado, 0)
    porcentaje = (
        round((abonado / plan.precio_total) * 100, 1) if plan.precio_total > 0 else 0
    )

    return {
        "id": plan.id,
        "viaje_id": plan.viaje_id,
        "cliente_nombre": plan.cliente_nombre,
        "telefono": plan.telefono,
        "cantidad_asientos_proyectados": plan.cantidad_asientos_proyectados,
        "precio_total": plan.precio_total,
        "estado": plan.estado.value if hasattr(plan.estado, "value") else plan.estado,
        "total_abonado": round(abonado, 2),
        "saldo_pendiente": round(pendiente, 2),
        "porcentaje_completado": min(porcentaje, 100.0),
        "token_id": plan.token_id,
        "token_codigo": plan.token.codigo if plan.token else None,
        "creado_en": plan.creado_en.isoformat() if plan.creado_en else None,
        "viaje": {
            "id": plan.viaje.id,
            "nombre": plan.viaje.nombre,
        } if plan.viaje else None,
        "movimientos": [
            {
                "id": m.id,
                "monto": float(monto_efectivo(m)),
                "monto_original": m.monto,
                "correcciones": [{"id": c.id, "monto_anterior": float(c.monto_anterior), "monto_nuevo": float(c.monto_nuevo), "motivo": c.motivo, "actor_id": c.actor_id, "fecha": c.creado_en.isoformat()} for c in m.correcciones],
                "fecha": m.fecha.isoformat() if m.fecha else None,
            }
            for m in plan.movimientos
        ],
    }


@atomic
def corregir_pago(db, plan_id, movimiento_id, data, user_id=None):
    initial = obtener_plan(db, plan_id)
    trip = lock_trip(db, initial.viaje_id, require_open=False)
    plan = db.query(AbonoPlan).filter_by(id=plan_id).populate_existing().with_for_update().one()
    if not data.confirmado: raise HTTPException(422, "Confirma que estás corrigiendo un error de registro, no una devolución.")
    prior = db.query(AbonoCorreccion).filter_by(plan_id=plan_id,operacion_id=data.operacion_id).first()
    if prior:
        if prior.movimiento_id!=movimiento_id or prior.monto_anterior!=data.monto_anterior or prior.monto_nuevo!=data.monto_nuevo or prior.motivo!=data.motivo:
            raise HTTPException(409,"La referencia de corrección ya se utilizó con otros datos.")
        db.expire(plan,["movimientos"])
        return plan
    movement = db.query(AbonoMovimiento).filter_by(id=movimiento_id,plan_id=plan_id).populate_existing().with_for_update().first()
    if not movement: raise HTTPException(404,"Pago no encontrado en este plan.")
    db.expire(movement,["correcciones"])
    before = monto_efectivo(movement)
    if before!=data.monto_anterior: raise HTTPException(409,"El pago cambió. Actualiza el historial antes de corregir.")
    if before==data.monto_nuevo: raise HTTPException(422,"El nuevo importe debe ser distinto del actual.")
    after = total_abonado(db,plan.id)-before+data.monto_nuevo
    if after<0 or after>Decimal(str(plan.precio_total)):
        raise HTTPException(409,"El ajuste supera el precio acordado o produce un saldo inválido; requiere conciliación.")
    token = None
    if plan.token_id:
        token = db.query(Token).filter_by(id=plan.token_id).populate_existing().with_for_update().one()
        if token.viaje_id!=plan.viaje_id: raise HTTPException(409,"El lote vinculado requiere conciliación.")
        if plan.estado!=EstadoAbonoPlan.CANCELADO and token.capacidad_total!=plan.cantidad_asientos_proyectados:
            raise HTTPException(409,"La cantidad del lote no coincide con el plan; requiere conciliación.")
        if plan.estado!=EstadoAbonoPlan.CANCELADO and token.cancelado_en:
            raise HTTPException(409,"El lote está cancelado; requiere conciliación antes del ajuste.")
        if plan.estado!=EstadoAbonoPlan.CANCELADO and after<Decimal(str(plan.precio_total)):
            actual = db.query(Ticket).filter(Ticket.token_id==token.id,Ticket.estado.is_distinct_from("cancelado")).count()
            if actual or token.capacidad_usada:
                raise HTTPException(409,"El ajuste dejaría saldo pendiente y el lote tiene tiquetes vigentes o uso inconsistente. No se canceló ningún tiquete ni se liberaron cupos. Requiere conciliación administrativa.")
    db.add(AbonoCorreccion(plan_id=plan.id,movimiento_id=movement.id,monto_anterior=before,monto_nuevo=data.monto_nuevo,
        motivo=data.motivo,actor_id=user_id or db.info.get("actor_id"),operacion_id=data.operacion_id))
    if plan.estado!=EstadoAbonoPlan.CANCELADO:
        if after<Decimal(str(plan.precio_total)):
            plan.estado=EstadoAbonoPlan.ACTIVO
            plan.emision_anticipada_autorizada=False
        else:
            plan.estado=EstadoAbonoPlan.COMPLETADO
            if token is None and admite_ventas(trip):
                token=nuevo_token(db,plan.viaje_id,plan.cantidad_asientos_proyectados,plan.cliente_nombre,user_id)
                plan.token_id=token.id
    db.flush()
    db.expire(movement,["correcciones"]);db.expire(plan,["movimientos"])
    audit(db,plan.viaje_id,"corregir_pago",data.motivo,plan_id=plan.id,token_id=plan.token_id,
          movimiento_id=movement.id,anterior=str(before),nuevo=str(data.monto_nuevo),estado=plan.estado.value)
    return plan

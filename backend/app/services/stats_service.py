# app/services/stats_service.py
from datetime import datetime, timezone

from sqlalchemy import case, func, select, cast, Numeric
from sqlalchemy.orm import Session

from app.core.config import ZONA_LOCAL
from app.models.abono import AbonoMovimiento, AbonoCorreccion, AbonoPlan, EstadoAbonoPlan
from app.models.asiento import Asiento, EstadoAsiento
from app.models.ticket import EstadoTicket, Ticket
from app.models.token import Token
from app.models.viaje import Viaje
from app.services.visibilidad_service import filtro_visible


def _ahora_local() -> datetime:
    """Hora local sin zona, comparable con Viaje.fecha_salida (se guarda como hora local)."""
    return datetime.now(ZONA_LOCAL).replace(tzinfo=None)


def _inicio_mes_utc() -> datetime:
    """Inicio del mes local expresado en UTC sin zona, comparable con creado_en/fecha (se guardan en UTC)."""
    inicio_local = datetime.now(ZONA_LOCAL).replace(day=1, hour=0, minute=0, second=0, microsecond=0)
    return inicio_local.astimezone(timezone.utc).replace(tzinfo=None)


def _fin_mes_utc():
    local = datetime.now(ZONA_LOCAL).replace(day=1,hour=0,minute=0,second=0,microsecond=0)
    next_month = local.replace(year=local.year+1,month=1) if local.month==12 else local.replace(month=local.month+1)
    return next_month.astimezone(timezone.utc).replace(tzinfo=None)


def _pagos_efectivos():
    corrections = select(AbonoCorreccion.movimiento_id,
        func.sum(AbonoCorreccion.monto_nuevo-AbonoCorreccion.monto_anterior).label("delta")).group_by(AbonoCorreccion.movimiento_id).subquery()
    return select(AbonoMovimiento.id,AbonoMovimiento.plan_id,AbonoMovimiento.fecha,
        (cast(AbonoMovimiento.monto,Numeric)+func.coalesce(corrections.c.delta,0)).label("monto")).outerjoin(corrections,corrections.c.movimiento_id==AbonoMovimiento.id).subquery()


def _ingresos_mes(db, inicio_mes, cancelados=False):
    payments = _pagos_efectivos()
    return float(db.query(func.coalesce(func.sum(payments.c.monto),0)).select_from(payments)
        .join(AbonoPlan,AbonoPlan.id==payments.c.plan_id).join(Viaje,Viaje.id==AbonoPlan.viaje_id)
        .filter(payments.c.fecha>=inicio_mes,payments.c.fecha<_fin_mes_utc(),
                Viaje.estado=="cancelado" if cancelados else Viaje.estado!="cancelado").scalar())


def _saldo_pendiente_abonos(db):
    """Saldo operativo de planes activos: excluye viajes cancelados o fuera de gracia."""
    payments = _pagos_efectivos()
    paid = select(payments.c.plan_id,func.sum(payments.c.monto).label("pagado")).group_by(payments.c.plan_id).subquery()
    rows = (db.query(AbonoPlan.precio_total,func.coalesce(paid.c.pagado,0))
        .outerjoin(paid,paid.c.plan_id==AbonoPlan.id).join(Viaje,Viaje.id==AbonoPlan.viaje_id)
        .filter(AbonoPlan.estado==EstadoAbonoPlan.ACTIVO,Viaje.estado!="cancelado",
                filtro_visible()).all())
    return sum(max(float(price)-float(amount),0) for price,amount in rows)


def _tickets_mes(db: Session, inicio_mes: datetime) -> int:
    """Emisiones del mes local en viajes no cancelados, sin aplicar la gracia."""
    return (
        db.query(func.count(Ticket.id))
        .join(Asiento, Asiento.id == Ticket.asiento_id)
        .join(Viaje, Viaje.id == Asiento.viaje_id)
        .filter(Ticket.creado_en >= inicio_mes, Ticket.creado_en < _fin_mes_utc(),
                Ticket.estado != EstadoTicket.CANCELADO, Viaje.estado != "cancelado")
        .scalar()
    )


def _ocupacion_por_viaje(db: Session, viaje_ids: list[int]) -> dict[int, dict[str, int]]:
    from app.services.capacidad_service import snapshots
    return {vid: {"capacidad": o.capacidad, "vendidos": o.vendidos, "abonados": o.pendientes,
                  "comprometidos": o.comprometidos, "incidencias": len(o.incidencias)}
            for vid, o in snapshots(db, viaje_ids).items()}


def obtener_stats_dashboard(db: Session) -> dict:
    inicio_mes = _inicio_mes_utc()

    # Viaje "activo": no cancelado y que aún no ha salido.
    viajes = (
        db.query(Viaje)
        .filter(Viaje.estado == "activo", Viaje.fecha_finalizacion.is_(None), Viaje.fecha_salida >= _ahora_local())
        .order_by(Viaje.fecha_salida.asc())
        .all()
    )
    ocupacion = _ocupacion_por_viaje(db, [v.id for v in viajes])

    capacidad_total = sum(o["capacidad"] for o in ocupacion.values())
    vendidos = sum(o["vendidos"] for o in ocupacion.values())
    abonados = sum(o["abonados"] for o in ocupacion.values())
    porcentaje = round((vendidos + abonados) / capacidad_total * 100, 1) if capacidad_total else 0.0

    proximo_viaje = None
    if viajes:
        proximo = viajes[0]
        o = ocupacion.get(proximo.id, {"capacidad": 0, "vendidos": 0, "abonados": 0})
        proximo_viaje = {
            "id": proximo.id,
            "nombre": proximo.nombre,
            "fecha_salida": proximo.fecha_salida.isoformat(),
            "asientos_restantes": max(o["capacidad"] - o["vendidos"] - o["abonados"], 0),
        }

    return {
        "ingresos_mes_actual": round(_ingresos_mes(db, inicio_mes), 2),
        "abonos_mes_viajes_cancelados": round(_ingresos_mes(db,inicio_mes,cancelados=True),2),
        "ocupacion_global_porcentaje": porcentaje,
        "incidencias_conciliacion": sum(o["incidencias"] for o in ocupacion.values()),
        "asientos_vendidos": vendidos,
        "asientos_abonados": abonados,
        "capacidad_total": capacidad_total,
        "saldo_pendiente_abonos": round(_saldo_pendiente_abonos(db), 2),
        "tickets_mes_actual": _tickets_mes(db, inicio_mes),
        "viajes_activos": len(viajes),
        "proximo_viaje": proximo_viaje,
    }

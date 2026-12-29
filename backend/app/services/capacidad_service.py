from app.services.visibilidad_service import admite_ventas
"""Única contabilidad comercial. Solo los vínculos por FK deduplican compras."""
from dataclasses import dataclass, field
from datetime import datetime
from functools import wraps
from fastapi import HTTPException
from sqlalchemy import func
from sqlalchemy.orm import Session
from app.core.config import ZONA_LOCAL
from app.models.viaje import Viaje
from app.models.asiento import Asiento, EstadoAsiento
from app.models.token import Token
from app.models.ticket import Ticket
from app.models.abono import AbonoPlan
from app.models.inventario import InventarioEvento


def atomic(fn):
    """Solo para operaciones de servicio externas; helpers nunca hacen COMMIT."""
    @wraps(fn)
    def run(db: Session, *args, **kwargs):
        try:
            result = fn(db, *args, **kwargs)
            db.commit()
            return result
        except Exception:
            db.rollback()
            raise
    return run


def lock_trip(db, viaje_id, *, require_open=True):
    trip = db.query(Viaje).filter(Viaje.id == viaje_id).populate_existing().with_for_update().first()
    if not trip:
        raise HTTPException(404, "Viaje no encontrado.")
    if require_open and (not admite_ventas(trip)):
        raise HTTPException(409, "El viaje no admite nuevas reservas.")
    return trip


@dataclass
class Capacidad:
    capacidad: int = 0
    vendidos: int = 0
    fisicamente_libres: int = 0
    pendientes_lotes: int = 0
    pendientes_abonos: int = 0
    comprometidos: int = 0
    incidencias: list[str] = field(default_factory=list)

    @property
    def disponibles(self): return max(min(self.capacidad - self.comprometidos, self.capacidad - self.vendidos), 0)

    @property
    def pendientes(self): return max(self.comprometidos - self.vendidos, 0)


def snapshots(db, viaje_ids):
    """Consultas por lotes: no hay consultas por asiento ni por comprador."""
    ids = list(viaje_ids)
    result = {i: Capacidad() for i in ids}
    if not ids: return result
    # Mantener la misma etapa comercial durante las consultas del dashboard.
    # Los escritores toman FOR UPDATE sobre estas mismas filas antes de mutar.
    db.query(Viaje.id).filter(Viaje.id.in_(ids)).order_by(Viaje.id).with_for_update(read=True).all()
    for vid, count in db.query(Asiento.viaje_id, func.count(Asiento.id)).filter(Asiento.viaje_id.in_(ids)).group_by(Asiento.viaje_id):
        result[vid].capacidad = count
    tokens = db.query(Token).filter(Token.viaje_id.in_(ids)).populate_existing().all()
    plans = db.query(AbonoPlan).filter(AbonoPlan.viaje_id.in_(ids)).populate_existing().all()
    tickets = db.query(Asiento.viaje_id, Ticket.token_id, func.count(Ticket.id)).join(Ticket, Ticket.asiento_id == Asiento.id).filter(
        Asiento.viaje_id.in_(ids), Ticket.estado.is_distinct_from("cancelado")).group_by(Asiento.viaje_id, Ticket.token_id).all()
    actual = {(vid, tid): n for vid, tid, n in tickets}
    linked = {p.token_id: p for p in plans if p.token_id is not None}
    seen = set()
    roots = {}
    for t in tokens:
        o = result[t.viaje_id]; used = actual.get((t.viaje_id, t.id), 0)
        seen.add((t.viaje_id, t.id))
        if used != (t.capacidad_usada or 0): o.incidencias.append(f"token:{t.id}:uso")
        if t.cancelado_en is not None:
            o.comprometidos += used  # Nunca ocultar tiquetes válidos históricos.
            roots[(t.viaje_id, t.id)] = used
            if used: o.incidencias.append(f"token:{t.id}:cancelado_con_tiquetes")
            continue
        quantity = t.capacidad_total
        p = linked.get(t.id)
        if p and p.viaje_id == t.viaje_id:
            quantity = max(quantity, p.cantidad_asientos_proyectados)
            if p.cantidad_asientos_proyectados != t.capacidad_total: o.incidencias.append(f"plan:{p.id}:cantidad")
            if p.estado.value == "cancelado": o.incidencias.append(f"plan:{p.id}:cancelado_con_token_activo")
        o.comprometidos += max(quantity, used)
        if p and p.estado.value == "activo": o.pendientes_abonos += max(quantity-used,0)
        else: o.pendientes_lotes += max(quantity-used,0)
        roots[(t.viaje_id, t.id)] = max(quantity, used)
        if used > t.capacidad_total: o.incidencias.append(f"token:{t.id}:sobreuso")
    token_by_id = {t.id: t for t in tokens}
    for p in plans:
        if p.estado.value == "cancelado": continue
        t = token_by_id.get(p.token_id)
        if t is None or t.viaje_id != p.viaje_id or t.cancelado_en is not None:
            result[p.viaje_id].comprometidos += p.cantidad_asientos_proyectados
            result[p.viaje_id].pendientes_abonos += p.cantidad_asientos_proyectados
            if p.token_id is not None or p.estado.value == "completado": result[p.viaje_id].incidencias.append(f"plan:{p.id}:vinculo")
    for vid, tid, count in tickets:
        result[vid].vendidos += count
        if (vid, tid) not in seen:
            result[vid].comprometidos += count
            result[vid].incidencias.append("tiquetes:sin_token_del_viaje")
    for vid, n in db.query(Asiento.viaje_id, func.count(Asiento.id)).filter(
        Asiento.viaje_id.in_(ids), Asiento.estado == EstadoAsiento.DISPONIBLE,
        ~db.query(Ticket.id).filter(Ticket.asiento_id == Asiento.id, Ticket.estado.is_distinct_from("cancelado")).exists(),
    ).group_by(Asiento.viaje_id): result[vid].fisicamente_libres = n
    # Un estado físico histórico sin tiquete no se libera ni se ignora por inferencia.
    unverified = {}
    for vid, seat_id, tid in db.query(Asiento.viaje_id, Asiento.id, Asiento.token_id).filter(
        Asiento.viaje_id.in_(ids), Asiento.estado.is_distinct_from(EstadoAsiento.DISPONIBLE),
        ~db.query(Ticket.id).filter(Ticket.asiento_id == Asiento.id, Ticket.estado.is_distinct_from("cancelado")).exists(),
    ):
        unverified[(vid, tid)] = unverified.get((vid, tid), 0) + 1
        result[vid].incidencias.append(f"asiento:{seat_id}:sin_tiquete")
    for key, count in unverified.items():
        # El FK del asiento identifica su compromiso; tampoco se cuenta dos veces.
        result[key[0]].comprometidos += max(actual.get(key, 0) + count - roots.get(key, actual.get(key, 0)), 0)
    for o in result.values():
        if o.comprometidos > o.capacidad: o.incidencias.append("viaje:sobrecapacidad")
    return result


def snapshot(db, viaje_id): return snapshots(db, [viaje_id])[viaje_id]


def require_growth(db, trip, delta):
    state = snapshot(db, trip.id)
    if not trip.bus or trip.bus.capacidad_total != state.capacidad:
        raise HTTPException(409, "Capacidad del bus y mapa inconsistentes; requiere conciliación.")
    if delta > 0 and state.comprometidos + delta > state.capacidad:
        raise HTTPException(409, f"Capacidad excedida. Quedan {state.disponibles} espacios comerciales sin comprometer.")


def audit(db, viaje_id, action, reason, *, token_id=None, plan_id=None, **data):
    db.add(InventarioEvento(viaje_id=viaje_id, token_id=token_id, plan_id=plan_id,
        accion=action, motivo=reason, datos=data, actor_id=db.info.get("actor_id")))


@atomic
def cancelar_viaje(db, viaje_id, motivo):
    from app.models.asientos_bloqueados import AsientoBloqueado
    trip = lock_trip(db, viaje_id, require_open=False)
    removed = db.query(AsientoBloqueado).filter(AsientoBloqueado.viaje_id == viaje_id).delete(synchronize_session=False)
    if trip.estado != "cancelado" or removed:
        trip.estado = "cancelado"
        audit(db, trip.id, "cancelar_viaje", motivo, bloqueos_retirados=removed)
    return {"message": "Viaje cancelado; historial y pagos conservados.", "accion": "soft_delete", "estado_actual": "cancelado"}

from app.services.pagos_service import total_abonado
from app.services.visibilidad_service import filtro_visible, admite_ventas
import uuid
import hashlib
from datetime import datetime, timezone
from typing import List
import json
from app.services.capacidad_service import atomic, lock_trip, audit
from app.models.asientos_bloqueados import AsientoBloqueado
from app.models.inventario import EmisionOperacion

from sqlalchemy.orm import Session
from fastapi import HTTPException, status

from app.core.config import ZONA_LOCAL
from app.models.ticket import Ticket, EstadoTicket
from app.models.token import Token
from app.models.abono import AbonoPlan, AbonoMovimiento, EstadoAbonoPlan
from sqlalchemy import func
from app.models.asiento import Asiento, EstadoAsiento
from app.models.viaje import Viaje
from app.schemas.ticket import (
    ReservarRequest,
    ReservarResponse,
    ReservaResultItem,
    InfoLotePublico,
)


# ═══════════════════════════════════════════════════════════
# PÚBLICO — Info del lote para la página de reserva
# ═══════════════════════════════════════════════════════════

def obtener_info_lote(db: Session, codigo: str) -> InfoLotePublico:
    """
    Devuelve la información pública de un lote:
    datos del viaje, asientos disponibles y ocupados.
    """
    token = db.query(Token).filter(Token.codigo == codigo).first()
    if not token:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="Código de lote no encontrado.",
        )

    viaje = db.query(Viaje).filter(Viaje.id == token.viaje_id).first()
    if not viaje:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="El viaje asociado a este lote no existe.",
        )
    if not admite_ventas(viaje):
        raise HTTPException(409, "El viaje no admite nuevas reservas.")

    # Todos los asientos del viaje
    asientos = (
        db.query(Asiento)
        .filter(Asiento.viaje_id == viaje.id)
        .order_by(Asiento.numero)
        .all()
    )

    occupied = unavailable_numbers(db, viaje.id)
    disponibles = [a.numero for a in asientos if a.numero not in occupied]
    ocupados = [a.numero for a in asientos if a.numero in occupied]

    if token.cancelado_en: raise HTTPException(409, "El compromiso comercial está cancelado.")
    validar_plan_emision(db, token)
    actual = db.query(Ticket).filter(Ticket.token_id == token.id, Ticket.estado.is_distinct_from("cancelado")).count()
    if actual != token.capacidad_usada:
        raise HTTPException(409, "El uso del lote requiere conciliación administrativa.")
    capacidad_disponible = token.capacidad_total - token.capacidad_usada

    return InfoLotePublico(
        viaje_nombre=viaje.nombre,
        viaje_fecha=viaje.fecha_salida.strftime("%Y-%m-%d") if viaje.fecha_salida else None,
        viaje_hora=viaje.hora_salida.strftime("%H:%M") if viaje.hora_salida else None,
        lugar_abordaje=viaje.lugar_abordaje,
        precio=float(viaje.precio) if viaje.precio else 0,
        capacidad_disponible=capacidad_disponible,
        asientos_disponibles=disponibles,
        asientos_ocupados=ocupados,
        total_asientos=len(asientos),
    )


# ═══════════════════════════════════════════════════════════
# PÚBLICO — Reservar asientos
# ═══════════════════════════════════════════════════════════

def generar_qr_hash() -> str:
    """Genera un hash único para el QR del ticket."""
    unique = f"{uuid.uuid4().hex}-{datetime.now(timezone.utc).timestamp()}"
    return hashlib.sha256(unique.encode()).hexdigest()[:16].upper()


@atomic
def reservar_asientos(db: Session, codigo: str, data: ReservarRequest, *, require_hold=False) -> ReservarResponse:
    initial = db.query(Token).filter(Token.codigo == codigo).first()
    if not initial: raise HTTPException(404, "Código de lote no encontrado.")
    trip = lock_trip(db, initial.viaje_id)
    token = db.query(Token).filter(Token.id == initial.id).populate_existing().with_for_update().one()
    if token.cancelado_en: raise HTTPException(409, "El compromiso comercial está cancelado.")
    validar_plan_emision(db, token)
    fingerprint = hashlib.sha256(json.dumps([x.model_dump(mode="json") for x in data.asientos], sort_keys=True).encode()).hexdigest()
    if data.operacion_id:
        previous = db.query(EmisionOperacion).filter_by(token_id=token.id, operacion_id=data.operacion_id).first()
        if previous:
            if previous.huella != fingerprint: raise HTTPException(409, "La operación ya fue utilizada para otra selección.")
            tickets = db.query(Ticket).filter(Ticket.id.in_(previous.ticket_ids)).order_by(Ticket.id).all()
            if len(tickets) != len(previous.ticket_ids) or any(t.estado == EstadoTicket.CANCELADO for t in tickets):
                raise HTTPException(409, "La emisión original fue cancelada; inicia una nueva selección.")
            return _emision_response(trip, tickets)
    numbers = [x.numero_asiento for x in data.asientos]
    if not numbers or len(numbers) != len(set(numbers)):
        raise HTTPException(422, "La selección contiene asientos repetidos o está vacía.")
    actual = db.query(Ticket).filter(Ticket.token_id == token.id, Ticket.estado.is_distinct_from("cancelado")).count()
    if actual != token.capacidad_usada:
        raise HTTPException(409, "El uso del lote requiere conciliación administrativa.")
    if len(numbers) > token.capacidad_total - actual:
        raise HTTPException(409, "El lote no tiene usos suficientes para esta selección.")
    seats = db.query(Asiento).filter(Asiento.viaje_id == trip.id, Asiento.numero.in_(numbers)).order_by(Asiento.id).populate_existing().with_for_update().all()
    if len(seats) != len(numbers): raise HTTPException(404, "Alguno de los asientos no existe.")
    now = datetime.now(timezone.utc)
    holds = db.query(AsientoBloqueado).filter(AsientoBloqueado.viaje_id == trip.id, AsientoBloqueado.numero_asiento.in_(numbers), AsientoBloqueado.expira_en > now).all()
    own = {h.numero_asiento for h in holds if data.session_id and h.session_id == data.session_id}
    if any(not data.session_id or h.session_id != data.session_id for h in holds):
        raise HTTPException(409, "Algún asiento está siendo seleccionado por otra persona.")
    if require_hold and own != set(numbers): raise HTTPException(409, "La selección venció. Selecciona de nuevo los asientos.")
    occupied = db.query(Ticket).filter(Ticket.asiento_id.in_([s.id for s in seats]), Ticket.estado.is_distinct_from("cancelado")).first()
    if occupied or any(s.estado != EstadoAsiento.DISPONIBLE for s in seats):
        raise HTTPException(409, "Algún asiento ya no está disponible.")
    by_number = {s.numero: s for s in seats}
    tickets = []
    for item in data.asientos:
        seat = by_number[item.numero_asiento]
        seat.estado = EstadoAsiento.RESERVADO
        seat.token_id = token.id
        ticket = Ticket(asiento_id=seat.id, token_id=token.id, nombre_pasajero=item.nombre_pasajero,
            email_pasajero=item.email_pasajero, telefono_pasajero=item.telefono_pasajero,
            punto_abordaje_pasajero=item.punto_abordaje_pasajero or trip.lugar_abordaje,
            qr_hash=generar_qr_hash(), estado=EstadoTicket.VALIDO)
        db.add(ticket); tickets.append(ticket)
    token.capacidad_usada = actual + len(tickets)
    db.query(AsientoBloqueado).filter(AsientoBloqueado.viaje_id == trip.id, AsientoBloqueado.numero_asiento.in_(numbers)).delete(synchronize_session=False)
    db.flush()
    if data.operacion_id:
        db.add(EmisionOperacion(token_id=token.id, operacion_id=data.operacion_id, huella=fingerprint, ticket_ids=[t.id for t in tickets]))
    audit(db, trip.id, "emitir", "Emisión de tiquetes", token_id=token.id, cantidad=len(tickets))
    return _emision_response(trip, tickets)


def _emision_response(trip, tickets):
    return ReservarResponse(message="Emisión confirmada.", viaje=trip.nombre, tickets=[ReservaResultItem(
        ticket_id=t.id, numero_asiento=t.asiento.numero, nombre_pasajero=t.nombre_pasajero, qr_hash=t.qr_hash
    ) for t in tickets])


# ═══════════════════════════════════════════════════════════
# ADMIN — Listar tickets
# ═══════════════════════════════════════════════════════════

def listar_tickets(
    db: Session,
    viaje_id: int | None = None,
    token_id: int | None = None,
    estado: str | None = None,
    incluir_pasados: bool = False,
) -> list[dict]:
    """Lista tickets con filtros opcionales, ocultando por defecto los de viajes finalizados."""
    # Unimos Asiento y Viaje desde el inicio para acceder a la fecha
    query = db.query(Ticket).join(Asiento).join(Viaje)

    if token_id:
        query = query.filter(Ticket.token_id == token_id)

    if viaje_id:
        query = query.filter(Asiento.viaje_id == viaje_id)

    if estado:
        query = query.filter(Ticket.estado == estado)
        
    if not incluir_pasados:
        query = query.filter(
            Viaje.estado != "cancelado",
            filtro_visible()
        )

    tickets = query.order_by(Ticket.creado_en.desc()).all()
    return [formatear_ticket(t) for t in tickets]


def listar_tickets_escaneados(
    db: Session,
    viaje_id: int | None = None,
    incluir_pasados: bool = False,
) -> list[dict]:
    """
    Historial de tickets ya escaneados (estado 'escaneado'), más recientes primero.
    Por defecto solo incluye viajes de hoy o futuros: se compara contra el inicio del día
    local y no contra la hora actual, para que un viaje que ya salió hoy siga visible.
    """
    query = (
        db.query(Ticket)
        .join(Asiento)
        .join(Viaje)
        .filter(Ticket.estado == EstadoTicket.USADO)
    )

    if viaje_id:
        query = query.filter(Asiento.viaje_id == viaje_id)

    if not incluir_pasados:
        query = query.filter(
            Viaje.estado != "cancelado",
            filtro_visible(),
        )

    tickets = query.order_by(Ticket.escaneado_en.desc().nulls_last()).all()
    return [formatear_ticket(t) for t in tickets]


# ═══════════════════════════════════════════════════════════
# ADMIN — Obtener ticket por ID
# ═══════════════════════════════════════════════════════════

def obtener_ticket(db: Session, ticket_id: int) -> dict:
    ticket = db.query(Ticket).filter(Ticket.id == ticket_id).first()
    if not ticket:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="Ticket no encontrado.",
        )
    return formatear_ticket(ticket)


# ═══════════════════════════════════════════════════════════
# ESCANEO — Validar QR
# ═══════════════════════════════════════════════════════════

@atomic
def escanear_ticket(db: Session, qr_hash: str) -> dict:
    """
    Valida un ticket por su QR hash:
    - Si es válido → lo marca como usado + timestamp de escaneo.
    - Si ya fue usado → informa que ya se escaneó.
    - Si está cancelado → informa que fue cancelado.
    - Si no existe → error 404.
    """
    ticket = db.query(Ticket).filter(Ticket.qr_hash == qr_hash).first()
    if not ticket:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="QR no válido. Este ticket no existe en el sistema.",
        )

    trip = lock_trip(db, ticket.asiento.viaje_id, require_open=False)
    ticket = db.query(Ticket).filter(Ticket.id == ticket.id).populate_existing().with_for_update().one()

    if trip.estado != "activo" or trip.fecha_finalizacion is not None or ticket.token.cancelado_en:
        return {"valido": False, "motivo": "cancelled", "message": "El viaje o compromiso está cancelado."}

    if ticket.estado == EstadoTicket.USADO:
        return {
            "valido": False,
            "motivo": "already_used",
            "message": f"Este ticket ya fue escaneado el {ticket.escaneado_en.strftime('%d/%m/%Y %H:%M') if ticket.escaneado_en else 'N/A'}.",
            "ticket": formatear_ticket(ticket),
        }

    if ticket.estado == EstadoTicket.CANCELADO:
        return {
            "valido": False,
            "motivo": "cancelled",
            "message": "Este ticket fue cancelado y no es válido para abordar.",
            "ticket": formatear_ticket(ticket),
        }

    # ── Ticket válido → marcar como usado ───────────────────
    ticket.estado = EstadoTicket.USADO
    ticket.escaneado_en = datetime.now(timezone.utc)
    audit(db, trip.id, "escanear", "Validación de abordaje", token_id=ticket.token_id, ticket_id=ticket.id)
    db.flush()

    return {
        "valido": True,
        "motivo": "success",
        "message": f"✓ Bienvenido, {ticket.nombre_pasajero}. Asiento #{ticket.asiento.numero}.",
        "ticket": formatear_ticket(ticket),
    }


# ═══════════════════════════════════════════════════════════
# ADMIN — Cancelar ticket
# ═══════════════════════════════════════════════════════════

@atomic
def cancelar_ticket(db: Session, ticket_id: int) -> dict:
    initial = db.query(Ticket).filter(Ticket.id == ticket_id).first()
    if not initial: raise HTTPException(404, "Ticket no encontrado.")
    if initial.token.viaje_id != initial.asiento.viaje_id:
        raise HTTPException(409, "El vínculo del tiquete requiere conciliación administrativa.")
    lock_trip(db, initial.asiento.viaje_id, require_open=False)
    token = db.query(Token).filter(Token.id == initial.token_id).populate_existing().with_for_update().first()
    seat = db.query(Asiento).filter(Asiento.id == initial.asiento_id).populate_existing().with_for_update().one()
    ticket = db.query(Ticket).filter(Ticket.id == ticket_id).populate_existing().with_for_update().one()
    if ticket.estado == EstadoTicket.CANCELADO:
        return {"message": "El tiquete ya estaba cancelado; no se modificó el compromiso.", "ticket": formatear_ticket(ticket)}
    if ticket.estado == EstadoTicket.USADO: raise HTTPException(409, "No se puede cancelar un tiquete escaneado.")
    ticket.estado = EstadoTicket.CANCELADO
    db.flush()
    active = db.query(Ticket).filter(Ticket.asiento_id == seat.id, Ticket.estado.is_distinct_from("cancelado")).first()
    seat.estado = EstadoAsiento.RESERVADO if active else EstadoAsiento.DISPONIBLE
    seat.token_id = active.token_id if active else None
    if token:
        token.capacidad_usada = db.query(Ticket).filter(Ticket.token_id == token.id, Ticket.estado.is_distinct_from("cancelado")).count()
    audit(db, seat.viaje_id, "cancelar_tiquete", "Recolocación; compromiso conservado", token_id=ticket.token_id, ticket_id=ticket.id)
    return {"message": "Tiquete cancelado. El compromiso conserva su capacidad para recolocación.", "ticket": formatear_ticket(ticket)}


# ═══════════════════════════════════════════════════════════
# HELPER
# ═══════════════════════════════════════════════════════════

def formatear_ticket(ticket: Ticket) -> dict:
    return {
        "id": ticket.id,
        "nombre_pasajero": ticket.nombre_pasajero,
        "email_pasajero": ticket.email_pasajero,
        "qr_hash": ticket.qr_hash,
        "estado": ticket.estado.value if hasattr(ticket.estado, "value") else ticket.estado,
        "numero_asiento": ticket.asiento.numero if ticket.asiento else None,
        "viaje_nombre": ticket.asiento.viaje.nombre if ticket.asiento and ticket.asiento.viaje else None,
        "viaje_id": ticket.asiento.viaje_id if ticket.asiento else None,
        "token_codigo": ticket.token.codigo if ticket.token else None,
        "escaneado_en": ticket.escaneado_en.isoformat() if ticket.escaneado_en else None,
        "creado_en": ticket.creado_en.isoformat() if ticket.creado_en else None,
    }

def unavailable_numbers(db, viaje_id, session_id=None):
    occupied = {n for (n,) in db.query(Asiento.numero).filter(Asiento.viaje_id == viaje_id, Asiento.estado != EstadoAsiento.DISPONIBLE)}
    occupied.update(n for (n,) in db.query(Asiento.numero).join(Ticket, Ticket.asiento_id == Asiento.id).filter(Asiento.viaje_id == viaje_id, Ticket.estado.is_distinct_from("cancelado")))
    occupied.update(h.numero_asiento for h in db.query(AsientoBloqueado).filter(AsientoBloqueado.viaje_id == viaje_id, AsientoBloqueado.expira_en > datetime.now(timezone.utc)) if not session_id or h.session_id != session_id)
    return occupied


def validar_plan_emision(db, token):
    plan = db.query(AbonoPlan).filter(AbonoPlan.token_id == token.id).first()
    if not plan: return
    if plan.viaje_id != token.viaje_id or plan.estado == EstadoAbonoPlan.CANCELADO:
        raise HTTPException(409, "El compromiso requiere conciliación administrativa.")
    paid = total_abonado(db,plan.id)
    if paid < plan.precio_total and not plan.emision_anticipada_autorizada:
        raise HTTPException(409, "El plan debe completar su pago antes de emitir tiquetes.")

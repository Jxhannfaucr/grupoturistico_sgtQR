from app.services.visibilidad_service import filtro_visible, visible_administracion, admite_ventas
from app.core.config import ZONA_LOCAL
import uuid
from html import escape
from app.models.inventario import EmisionOperacion
from app.services.capacidad_service import audit, cancelar_viaje
from app.schemas.abono import CancelacionCompromiso
from fastapi import APIRouter, Depends, HTTPException, Query
from sqlalchemy.orm import Session, joinedload, object_session
from sqlalchemy import func
from typing import List, Optional
from datetime import datetime, timezone, timedelta
from pydantic import BaseModel, Field

# pdfs
import io
import base64
import qrcode
from fastapi.responses import StreamingResponse
from jinja2 import Environment, FileSystemLoader
from xhtml2pdf import pisa

from app.database import get_db
from app.models.viaje import Viaje
from app.models.bus import Bus
from app.models.token import Token
from app.models.asiento import Asiento, EstadoAsiento
from app.models.ticket import Ticket
from app.models.asientos_bloqueados import AsientoBloqueado
from app.schemas.viaje import ViajeCreate, ViajeUpdate
from app.schemas.ticket import ReservarRequest, ReservarAsientoItem
from app.services.ticket_service import reservar_asientos, unavailable_numbers
from app.services.capacidad_service import atomic, lock_trip, snapshot, snapshots
from app.routes.auth import get_current_user, require_admin, require_operator

# envio mails
from fastapi import BackgroundTasks
from app.services.email_service import enviar_tiquetes_async

router = APIRouter(prefix="/viajes", tags=["viajes"])

# ─── SCHEMAS LOCALES ────────────────────────────────────────
class BloqueoRequest(BaseModel):
    numero_asiento: str = Field(..., min_length=1, max_length=20)
    session_id: str = Field(..., min_length=1, max_length=100)

class PasajeroReserva(ReservarAsientoItem):
    pass

class ReservaRequestFinal(BaseModel):
    operacion_id: str = Field(..., min_length=16, max_length=80)
    token: str
    session_id: str = Field(..., min_length=1, max_length=100)
    asientos: List[PasajeroReserva] = Field(..., min_length=1)

# ─── ENDPOINTS ADMINISTRATIVOS ───────────────────────────────
@router.post("/", status_code=201)
def crear_viaje(
    viaje_data: ViajeCreate,
    db: Session = Depends(get_db),
    current_user: dict = Depends(require_admin)
):
    bus = db.query(Bus).filter(Bus.id == viaje_data.bus_id).with_for_update().first()
    if not bus:
        raise HTTPException(status_code=404, detail="El bus seleccionado no existe")
    
    hora_salida = datetime.strptime(viaje_data.hora_salida, "%H:%M").time()
    fecha_completa = datetime.combine(viaje_data.fecha_salida, hora_salida)
    
    viaje = Viaje(
        nombre=viaje_data.nombre,
        fecha_salida=fecha_completa,
        hora_salida=hora_salida,
        lugar_abordaje=viaje_data.lugar_abordaje,
        precio=viaje_data.precio,
        bus_id=viaje_data.bus_id,
        creado_por=current_user.get("id")
    )
    
    db.add(viaje)
    db.flush()
    
    for i in range(1, bus.capacidad_total + 1):
        asiento = Asiento(
            viaje_id=viaje.id,
            numero=str(i),
            estado=EstadoAsiento.DISPONIBLE 
        )
        db.add(asiento)
    
    db.commit()
    db.refresh(viaje)
    
    return {
        "message": "Viaje creado exitosamente",
        "viaje": {
            "id": viaje.id,
            "nombre": viaje.nombre,
            "fecha_salida": viaje.fecha_salida.isoformat(),
            "hora_salida": viaje.hora_salida.strftime("%H:%M"),
            "lugar_abordaje": viaje.lugar_abordaje,
            "precio": float(viaje.precio),
            "bus_id": viaje.bus_id,
            "asientos_generados": bus.capacidad_total
        }
    }

@router.get("/")
def obtener_viajes(
    fecha: Optional[str] = Query(None),
    bus_id: Optional[int] = Query(None),
    estado: Optional[str] = Query(None),
    incluir_pasados: bool = Query(False),
    db: Session = Depends(get_db),
    current_user: dict = Depends(require_admin)
):
    query = db.query(Viaje).options(joinedload(Viaje.bus))
    
    if fecha:
        fecha_filter = datetime.strptime(fecha, "%Y-%m-%d")
        query = query.filter(Viaje.fecha_salida >= fecha_filter)
    
    if bus_id:
        query = query.filter(Viaje.bus_id == bus_id)
    
    if estado == "proximos":
        query = query.filter(Viaje.fecha_salida >= datetime.now(ZONA_LOCAL).replace(tzinfo=None), Viaje.estado == "activo", Viaje.fecha_finalizacion.is_(None))
    elif estado == "pasados":
        query = query.filter(Viaje.fecha_salida < datetime.now(ZONA_LOCAL).replace(tzinfo=None))
    
    if estado not in ("proximos","pasados") and not incluir_pasados:
        query = query.filter(filtro_visible())
    viajes = query.order_by(Viaje.fecha_salida.desc()).all()
    inventory = snapshots(db, [v.id for v in viajes])
    tokens = dict(db.query(Token.viaje_id, func.count(Token.id)).filter(Token.viaje_id.in_([v.id for v in viajes])).group_by(Token.viaje_id).all())
    return [formatear_viaje(v, inventory[v.id], tokens.get(v.id,0)) for v in viajes]

@router.get("/{viaje_id}")
def obtener_viaje(
    viaje_id: int,
    db: Session = Depends(get_db),
    current_user: dict = Depends(require_admin)
):
    viaje = db.query(Viaje).filter(Viaje.id == viaje_id).first()
    if not viaje:
        raise HTTPException(status_code=404, detail="Viaje no encontrado")
    return formatear_viaje(viaje)

@router.put("/{viaje_id}")
def actualizar_viaje(
    viaje_id: int,
    viaje_data: ViajeUpdate,
    db: Session = Depends(get_db),
    current_user: dict = Depends(require_admin)
):
    viaje = lock_trip(db, viaje_id, require_open=False)
    
    if viaje_data.bus_id and viaje_data.bus_id != viaje.bus_id:
        if snapshot(db, viaje_id).comprometidos or db.query(Ticket).join(Asiento).filter(Asiento.viaje_id == viaje_id).first():
            raise HTTPException(409, "El viaje tiene compromisos o historial; requiere conciliación antes de cambiar bus.")
        tickets = db.query(Ticket).join(Asiento).filter(Asiento.viaje_id == viaje_id).count()
        if tickets > 0 or db.query(Token).filter(Token.viaje_id == viaje_id).first() or db.query(Viaje).filter(Viaje.id == viaje_id).one().abonos:
            raise HTTPException(status_code=400, detail="No se puede cambiar el bus porque ya hay tickets emitidos")
        
        bus = db.query(Bus).filter(Bus.id == viaje_data.bus_id).with_for_update().first()
        if not bus:
            raise HTTPException(status_code=404, detail="Bus no encontrado")
        
        db.query(AsientoBloqueado).filter(AsientoBloqueado.viaje_id == viaje_id).delete(synchronize_session=False)
        audit(db, viaje_id, "cambiar_bus", "Cambio de bus sin compromisos ni historial", anterior=viaje.bus_id, nuevo=bus.id)
        db.query(Asiento).filter(Asiento.viaje_id == viaje_id).delete()
        for i in range(1, bus.capacidad_total + 1):
            db.add(Asiento(viaje_id=viaje_id, numero=str(i), estado="disponible"))
        
        viaje.bus_id = viaje_data.bus_id
    
    update_data = viaje_data.model_dump(exclude_unset=True)
    if "nombre" in update_data: viaje.nombre = update_data["nombre"]
    if "lugar_abordaje" in update_data: viaje.lugar_abordaje = update_data["lugar_abordaje"]
    if "precio" in update_data: viaje.precio = update_data["precio"]
    
    if "fecha_salida" in update_data or "hora_salida" in update_data:
        fecha = viaje.fecha_salida.date()
        hora = viaje.hora_salida
        if "fecha_salida" in update_data: fecha = update_data["fecha_salida"]
        if "hora_salida" in update_data:
            hora = datetime.strptime(update_data["hora_salida"], "%H:%M").time()
            viaje.hora_salida = hora
        viaje.fecha_salida = datetime.combine(fecha, hora)
    
    db.commit()
    db.refresh(viaje)
    return {"message": "Viaje actualizado exitosamente", "viaje": formatear_viaje(viaje)}

@router.delete("/{viaje_id}")
def eliminar_viaje(
    viaje_id: int,
    data: CancelacionCompromiso,
    db: Session = Depends(get_db),
    current_user: dict = Depends(require_admin)
):
    return cancelar_viaje(db, viaje_id, data.motivo)

@router.get("/{viaje_id}/asientos-admin")
def obtener_asientos_admin(
    viaje_id: int, 
    db: Session = Depends(get_db), 
    current_user: dict = Depends(require_admin)
):
    """Devuelve el mapa de asientos con la información detallada del pasajero para uso logístico."""
    viaje = db.query(Viaje).filter(Viaje.id == viaje_id).first()
    if not viaje:
        raise HTTPException(status_code=404, detail="Viaje no encontrado")
    
    inventory = snapshot(db, viaje_id)
    asientos_db = db.query(Asiento).filter(Asiento.viaje_id == viaje_id).all()
    
    # Obtenemos solo los tickets válidos o escaneados (ignoramos cancelados)
    tickets_db = db.query(Ticket).options(joinedload(Ticket.token)).join(Asiento).filter(
        Asiento.viaje_id == viaje_id,
        Ticket.estado.is_distinct_from("cancelado")
    ).all()
    
    tickets_map = {t.asiento_id: t for t in tickets_db}
    
    resultado = []
    for a in asientos_db:
        t = tickets_map.get(a.id)
        resultado.append({
            "numero": a.numero,
            "estado_asiento": a.estado.value if hasattr(a.estado, 'value') else str(a.estado),
            "pasajero": {
                "nombre": t.nombre_pasajero,
                "email": t.email_pasajero,
                "telefono": t.telefono_pasajero,
                "estado_ticket": t.estado.value if hasattr(t.estado, 'value') else str(t.estado),
                "token": t.token.codigo if t.token else None
            } if t else None
        })
        
    tipo_plantilla = viaje.bus.tipo_plantilla if viaje.bus and hasattr(viaje.bus, 'tipo_plantilla') else "2x2_estandar"
    total_asientos = viaje.bus.capacidad_total if viaje.bus else len(asientos_db)
    
    return {
        "viaje_id": viaje.id,
        "precio": float(viaje.precio) if viaje.precio else 0.0,
        "total_asientos": total_asientos,
        "tipo_plantilla": tipo_plantilla,
        "capacidad_comercial": {"total": inventory.capacidad, "emitidos": inventory.vendidos,
          "fisicamente_libres": inventory.fisicamente_libres, "pendientes_lotes": inventory.pendientes_lotes,
          "pendientes_abonos": inventory.pendientes_abonos, "comprometidos": inventory.comprometidos,
          "disponibles_venta": min(inventory.disponibles, inventory.fisicamente_libres) if admite_ventas(viaje) else 0,
          "incidencias": len(inventory.incidencias)},
        "estado_viaje": viaje.estado,
        "mapa": resultado
    }

# ─── ENDPOINTS DE EXPORTACIÓN ───────────────────────────────
@router.get("/{viaje_id}/exportar-pasajeros")
def exportar_pasajeros_pdf(
    viaje_id: int,
    db: Session = Depends(get_db),
    current_user: dict = Depends(require_admin)
):
    """Genera y descarga un archivo PDF con el manifiesto de pasajeros del viaje."""
    viaje = db.query(Viaje).filter(Viaje.id == viaje_id).first()
    if not viaje:
        raise HTTPException(status_code=404, detail="Viaje no encontrado")
    
    tickets = db.query(Ticket).join(Asiento).filter(
        Asiento.viaje_id == viaje_id, Ticket.estado.is_distinct_from("cancelado")).all()
    if not tickets:
        raise HTTPException(status_code=400, detail="No hay pasajeros registrados en este viaje aún.")

    # Fechas formateadas
    fecha_str = viaje.fecha_salida.strftime("%d/%m/%Y") if viaje.fecha_salida else "--"
    hora_str = viaje.hora_salida.strftime("%I:%M %p") if viaje.hora_salida else "--"

    # Construcción de la plantilla HTML en texto plano
    html_content = f"""
    <html>
    <head>
        <meta charset="UTF-8">
        <style>
            @page {{ size: letter; margin: 1.5cm; }}
            body {{ font-family: Helvetica, Arial, sans-serif; font-size: 11px; color: #333; }}
            h1 {{ text-align: center; color: #171717; margin-bottom: 5px; }}
            .subtitle {{ text-align: center; font-size: 14px; color: #666; margin-bottom: 20px; }}
            
            /* table-layout: fixed obliga a respetar los anchos definidos en los <th> */
            table {{ width: 100%; border-collapse: collapse; margin-top: 15px; table-layout: fixed; }}
            
            /* word-wrap: break-word fuerza el salto de línea si el texto supera la celda */
            th, td {{ border: 1px solid #e5e7eb; padding: 8px 6px; text-align: left; word-wrap: break-word; }}
            
            th {{ background-color: #f3f4f6; font-weight: bold; color: #374151; }}
            .row-alt {{ background-color: #f9fafb; }}
        </style>
    </head>
    <body>
        <h1>Manifiesto de Pasajeros</h1>
        <div class="subtitle">
            <strong>Viaje:</strong> {escape(viaje.nombre)} |
            <strong>Fecha:</strong> {fecha_str} a las {hora_str}
        </div>
        <table>
            <thead>
                <tr>
                    <th width="8%">Asiento</th>
                    <th width="22%">Pasajero</th>
                    <th width="20%">Email</th>
                    <th width="15%">Teléfono</th>
                    <th width="20%">Punto de Abordaje</th>
                    <th width="15%">Estado</th>
                </tr>
            </thead>
            <tbody>
    """
    
    # Inyectar las filas de los pasajeros
    for idx, t in enumerate(tickets):
        estado_val = t.estado.value if hasattr(t.estado, 'value') else str(t.estado)
        row_class = "row-alt" if idx % 2 != 0 else ""
        
        # Intervención: Forzar salto de línea en correos largos para xhtml2pdf
        email_raw = escape(t.email_pasajero or "") or '-'
        if email_raw != '-':
            # Divide el string cada 20 caracteres y lo une con un <br/>
            email_format = "<br/>".join([email_raw[i:i+20] for i in range(0, len(email_raw), 20)])
        else:
            email_format = '-'
        
        html_content += f"""
                <tr class="{row_class}">
                    <td style="text-align: center;"><strong>{t.asiento.numero}</strong></td>
                    <td>{escape(t.nombre_pasajero)}</td>
                    <td>{email_format}</td>
                    <td>{escape(t.telefono_pasajero or '-')}</td>
                    <td>{escape(t.punto_abordaje_pasajero or '-')}</td>
                    <td>{escape(estado_val.upper())}</td>
                </tr>
        """
        
    html_content += """
            </tbody>
        </table>
    </body>
    </html>
    """

    # Compilar a PDF en memoria
    pdf_file = io.BytesIO()
    pisa_status = pisa.CreatePDF(io.StringIO(html_content), dest=pdf_file)
    
    if pisa_status.err:
        raise HTTPException(status_code=500, detail="Error al compilar el PDF del manifiesto")

    pdf_file.seek(0)
    
    # Preparar el archivo de salida
    nombre_limpio = "".join(c for c in viaje.nombre if c.isalnum() or c in (' ', '_')).replace(' ', '_')
    filename = f"Manifiesto_{nombre_limpio}_{viaje_id}.pdf"
    
    return StreamingResponse(
        pdf_file, 
        media_type="application/pdf", 
        headers={"Content-Disposition": f"attachment; filename={filename}"}
    )

# ─── ENDPOINTS PÚBLICOS (SISTEMA DE ASIENTOS) ────────────────
@router.get("/publico/{viaje_id}")
def obtener_viaje_publico(
    viaje_id: int, 
    session_id: Optional[str] = Query(None),
    db: Session = Depends(get_db)
):
    viaje = db.query(Viaje).filter(Viaje.id == viaje_id).first()
    if not viaje:
        raise HTTPException(status_code=404, detail="El enlace no es válido.")
    
    if not admite_ventas(viaje): raise HTTPException(409, "El viaje no admite reservas.")
    occupied = unavailable_numbers(db, viaje_id, session_id)
    from app.models.asientos_bloqueados import AsientoBloqueado
    mis_asientos = [h.numero_asiento for h in db.query(AsientoBloqueado).filter(
        AsientoBloqueado.viaje_id == viaje_id, AsientoBloqueado.session_id == session_id,
        AsientoBloqueado.expira_en > datetime.now(timezone.utc))] if session_id else []
    ocupados_por_otros = sorted(occupied)

    total_asientos = viaje.bus.capacidad_total if viaje.bus else 0
    tipo_plantilla = viaje.bus.tipo_plantilla if viaje.bus and hasattr(viaje.bus, 'tipo_plantilla') else "2x2_estandar"
    
    return {
        "id": viaje.id,
        "nombre": viaje.nombre,
        "fecha_salida": viaje.fecha_salida.isoformat() if viaje.fecha_salida else None,
        "hora_salida": viaje.hora_salida.strftime("%H:%M") if viaje.hora_salida else None,
        "lugar_abordaje": viaje.lugar_abordaje,
        "precio": float(viaje.precio) if viaje.precio else 0.0,
        "total_asientos": total_asientos,
        "asientos_ocupados": list(set(ocupados_por_otros)),
        "mis_asientos": mis_asientos,
        "tipo_plantilla": tipo_plantilla
    }

@router.post("/{viaje_id}/bloquear-asiento")
def bloquear_asiento(viaje_id: int, req: BloqueoRequest, db: Session = Depends(get_db)):
    return _bloquear(db, viaje_id, req)


@atomic
def _bloquear(db, viaje_id, req):
    lock_trip(db, viaje_id)
    seat = db.query(Asiento).filter(Asiento.viaje_id == viaje_id, Asiento.numero == req.numero_asiento).with_for_update().first()
    if not seat: raise HTTPException(404, "Asiento no encontrado.")
    if req.numero_asiento in unavailable_numbers(db, viaje_id, req.session_id):
        raise HTTPException(409, "El asiento ya no está disponible.")
    hold = db.query(AsientoBloqueado).filter(AsientoBloqueado.viaje_id == viaje_id, AsientoBloqueado.numero_asiento == req.numero_asiento).first()
    if hold is None:
        hold = AsientoBloqueado(viaje_id=viaje_id, numero_asiento=req.numero_asiento, session_id=req.session_id)
        db.add(hold)
    hold.session_id = req.session_id
    hold.expira_en = datetime.now(timezone.utc) + timedelta(minutes=5)
    return {"status": "success"}


@router.delete("/{viaje_id}/liberar-asiento")
def liberar_asiento(viaje_id: int, req: BloqueoRequest, db: Session = Depends(get_db)):
    return _liberar(db, viaje_id, req)


@atomic
def _liberar(db, viaje_id, req):
    lock_trip(db, viaje_id, require_open=False)
    db.query(AsientoBloqueado).filter(AsientoBloqueado.viaje_id == viaje_id,
        AsientoBloqueado.numero_asiento == req.numero_asiento, AsientoBloqueado.session_id == req.session_id).delete()
    return {"status": "success"}


@router.post("/{viaje_id}/reservar")
def confirmar_reserva(viaje_id: int, req: ReservaRequestFinal, background_tasks: BackgroundTasks, db: Session = Depends(get_db)):
    # Mismo servicio para los dos checkouts. No confirmar ni enviar errores SQL aquí.
    token = db.query(Token).filter(Token.codigo == req.token, Token.viaje_id == viaje_id).first()
    if not token: raise HTTPException(404, "Autorización no válida para este viaje.")
    data = ReservarRequest(asientos=[p.model_dump() for p in req.asientos], session_id=req.session_id, operacion_id=req.operacion_id)
    result = reservar_asientos(db, req.token, data, require_hold=True)
    # La reserva ya está confirmada. Fallos de notificación nunca cambian su resultado.
    try:
        tickets = db.query(Ticket).filter(Ticket.id.in_([t.ticket_id for t in result.tickets])).all()
        email = next((t.email_pasajero for t in tickets if t.email_pasajero), None)
        send = bool(email)
        if email and req.operacion_id:
            claimed = db.query(EmisionOperacion).filter_by(token_id=token.id, operacion_id=req.operacion_id, notificacion_reclamada=False).update({"notificacion_reclamada": True})
            db.commit()
            send = bool(claimed)
        if send:
            background_tasks.add_task(enviar_tiquetes_async, email, token.viaje, tickets)
    except Exception:
        db.rollback()
    return {"status": "success", "message": "Reserva confirmada.", "hashes": [t.qr_hash for t in result.tickets]}


# ─── ESTADÍSTICAS Y HELPERS ──────────────────────────────────
@router.get("/{viaje_id}/capacidad")
def capacidad_viaje(viaje_id: int, db: Session = Depends(get_db), current_user: dict = Depends(require_admin)):
    from dataclasses import asdict
    if not db.get(Viaje, viaje_id): raise HTTPException(404, "Viaje no encontrado.")
    state = snapshot(db, viaje_id)
    return {**asdict(state), "disponibles": state.disponibles, "pendientes": state.pendientes}


@router.get("/{viaje_id}/stats")
def stats_viaje(viaje_id: int, db: Session = Depends(get_db), current_user: dict = Depends(require_admin)):
    viaje = db.query(Viaje).filter(Viaje.id == viaje_id).first()
    if not viaje: raise HTTPException(status_code=404, detail="Viaje no encontrado")
    
    total = db.query(Asiento).filter(Asiento.viaje_id == viaje_id).count()
    disponibles = total - len(unavailable_numbers(db, viaje_id))
    reservados = snapshot(db, viaje_id).vendidos
    validados = db.query(Ticket).join(Asiento).filter(Asiento.viaje_id == viaje_id, Ticket.estado == "valido").count()
    escaneados = db.query(Ticket).join(Asiento).filter(Asiento.viaje_id == viaje_id, Ticket.estado == "escaneado").count()
    
    return {
        "total_asientos": total,
        "asientos_disponibles": disponibles,
        "asientos_reservados": reservados,
        "tickets_validados": validados,
        "tickets_escaneados": escaneados,
        "porcentaje_ocupacion": round((reservados / total * 100), 1) if total > 0 else 0
    }

def formatear_viaje(viaje: Viaje, inventory=None, token_count=None) -> dict:
    if inventory is None: inventory = snapshot(object_session(viaje), viaje.id)
    asientos_vendidos = inventory.vendidos
    return {
        "id": viaje.id,
        "nombre": viaje.nombre,
        "fecha_salida": viaje.fecha_salida.isoformat() if viaje.fecha_salida else None,
        "hora_salida": viaje.hora_salida.strftime("%H:%M") if viaje.hora_salida else None,
        "lugar_abordaje": viaje.lugar_abordaje,
        "precio": float(viaje.precio) if viaje.precio else 0,
        "bus_id": viaje.bus_id,
        "bus": {
            "id": viaje.bus.id,
            "nombre": viaje.bus.nombre,
            "capacidad_total": viaje.bus.capacidad_total
        } if viaje.bus else None,
        "creado_por": viaje.creado_por,
        "creado_en": viaje.creado_en.isoformat() if viaje.creado_en else None,
        "tokens_count": token_count if token_count is not None else len(viaje.tokens),
        "asientos_count": inventory.capacidad,
        "asientos_vendidos_count": asientos_vendidos,
        "fecha_finalizacion": viaje.fecha_finalizacion.isoformat() if viaje.fecha_finalizacion else None,
        "admite_ventas": admite_ventas(viaje),
        "visible_administracion": visible_administracion(viaje),
        "estado": getattr(viaje, "estado", "activo")
    }

class PdfTiquetesRequest(BaseModel):
    hashes: List[str] = Field(..., min_length=1, max_length=200)


@router.post("/{viaje_id}/descargar-pdf")
def descargar_pdf_publico(viaje_id: int, data: PdfTiquetesRequest, db: Session = Depends(get_db)):
    viaje = db.get(Viaje, viaje_id)
    if not viaje or viaje.estado != "activo" or viaje.fecha_finalizacion is not None: raise HTTPException(409, "El viaje no admite emisión de documentos.")
    if len(set(data.hashes)) != len(data.hashes): raise HTTPException(422, "Solicitud inválida.")
    tickets = db.query(Ticket).join(Asiento).join(Token, Ticket.token_id == Token.id).filter(
        Asiento.viaje_id == viaje_id, Token.viaje_id == viaje_id, Token.cancelado_en.is_(None),
        Ticket.qr_hash.in_(data.hashes), Ticket.estado.is_distinct_from("cancelado")).order_by(Ticket.id).all()
    if len(tickets) != len(data.hashes): raise HTTPException(404, "No se encontraron los tiquetes autorizados.")
    return _render_pdf(viaje, tickets)


@router.get("/{viaje_id}/descargar-pdf")
def descargar_pdf(viaje_id: int, asientos: str, db: Session = Depends(get_db), current_user: dict = Depends(require_admin)):
    viaje = db.get(Viaje, viaje_id)
    if not viaje: raise HTTPException(404, "Viaje no encontrado.")
    tickets = db.query(Ticket).join(Asiento).filter(Asiento.viaje_id == viaje_id,
        Asiento.numero.in_(asientos.split(",")), Ticket.estado.is_distinct_from("cancelado")).all()
    if not tickets: raise HTTPException(404, "No se encontraron los tiquetes solicitados.")
    return _render_pdf(viaje, tickets)


def _render_pdf(viaje, tickets_db):
    viaje_id = viaje.id
    # Preparar únicamente los tiquetes autorizados e inyectar el QR en Base64
    tickets_data = []
    for t in tickets_db:
        # Generar código QR
        qr = qrcode.QRCode(version=1, box_size=5, border=1)
        qr.add_data(t.qr_hash)
        qr.make(fit=True)
        img = qr.make_image(fill_color="black", back_color="white")
        
        # Guardar en memoria y convertir a texto Base64 para incrustar en HTML
        buffered = io.BytesIO()
        img.save(buffered, format="PNG")
        img_b64 = base64.b64encode(buffered.getvalue()).decode("utf-8")

        tickets_data.append({
            "nombre_pasajero": t.nombre_pasajero,
            "lugar_abordaje": t.punto_abordaje_pasajero or viaje.lugar_abordaje,
            "numero_asiento": t.asiento.numero,
            "qr_base64": img_b64
        })

    # 3. Cargar la plantilla HTML con Jinja2
    env = Environment(loader=FileSystemLoader("app/templates"), autoescape=True)
    template = env.get_template("tiquete.html")
    
    # Formatear fechas de forma segura
    fecha_str = viaje.fecha_salida.strftime("%d/%m/%Y") if viaje.fecha_salida else "--"
    hora_str = viaje.hora_salida.strftime("%I:%M %p") if viaje.hora_salida else "--"

    from pathlib import Path

    logo_path = Path("app/templates/logo_optimizado.jpg")

    with open(logo_path, "rb") as f:
        logo_b64 = base64.b64encode(f.read()).decode("utf-8")

    html_renderizado = template.render(
        viaje={
            "nombre": viaje.nombre,
            "fecha_salida": fecha_str,
            "hora_salida": hora_str
        },
        tickets=tickets_data,
        logo_b64=logo_b64
    )

    # 4. Convertir HTML a PDF en memoria (xhtml2pdf)
    pdf_file = io.BytesIO()
    pisa_status = pisa.CreatePDF(io.StringIO(html_renderizado), dest=pdf_file)
    
    if pisa_status.err:
        raise HTTPException(status_code=500, detail="Error al compilar el PDF")

    pdf_file.seek(0)

    # 5. Devolver como descarga binaria
    return StreamingResponse(
        pdf_file, 
        media_type="application/pdf", 
        headers={"Content-Disposition": f"attachment; filename=Tiquetes_{viaje.nombre}.pdf"}
    )

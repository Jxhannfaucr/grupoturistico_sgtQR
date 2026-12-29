from fastapi import APIRouter, Depends
from sqlalchemy.orm import Session
from datetime import datetime, timezone

from app.database import get_db
from app.models.viaje import Viaje
from app.models.bus import Bus
from app.models.ticket import Ticket
from app.services.stats_service import obtener_stats_dashboard, _ahora_local
from app.routes.auth import get_current_user, require_admin, require_operator

router = APIRouter(prefix="/dashboard", tags=["dashboard"])


@router.get("/stats")
def get_dashboard_stats(
    db: Session = Depends(get_db),
    current_user: dict = Depends(require_admin)
):
    ahora = _ahora_local()
    inventario = obtener_stats_dashboard(db)

    viajes_activos = db.query(Viaje).filter(
        Viaje.fecha_salida >= ahora,
        Viaje.estado != "cancelado"
    ).count()

    viajes_realizados = db.query(Viaje).filter(
        Viaje.fecha_salida < ahora,
        Viaje.estado != "cancelado"
    ).count()

    total_buses = db.query(Bus).count()

    total_tickets = db.query(Ticket).count()

    vendidos = inventario["asientos_vendidos"]

    proximo_viaje = db.query(Viaje).filter(
        Viaje.fecha_salida >= ahora,
        Viaje.estado != "cancelado"
    ).order_by(Viaje.fecha_salida.asc()).first()

    return {
        "viajes_activos": viajes_activos,
        "viajes_realizados": viajes_realizados,
        "total_buses": total_buses,
        "total_tickets": total_tickets,
        "vendidos": vendidos,
        "comprometidos": vendidos + inventario["asientos_abonados"],
        "capacidad_total": inventario["capacidad_total"],
        "incidencias_conciliacion": inventario["incidencias_conciliacion"],
        "proximo_viaje": {
            "id": proximo_viaje.id if proximo_viaje else None,
            "nombre": proximo_viaje.nombre if proximo_viaje else None,
            "fecha_salida": proximo_viaje.fecha_salida.isoformat() if proximo_viaje else None,
            "hora_salida": proximo_viaje.hora_salida.strftime("%H:%M") if proximo_viaje and proximo_viaje.hora_salida else None,
        } if proximo_viaje else None
    }

"""Gracia administrativa: no modifica estados ni habilita operaciones comerciales."""
from datetime import datetime, timedelta, timezone
from sqlalchemy import func, text
from app.core.config import ZONA_LOCAL
from app.models.viaje import Viaje


def limite_visibilidad(viaje):
    if viaje.fecha_finalizacion is not None:
        end = viaje.fecha_finalizacion
        if end.tzinfo is None:
            end = end.replace(tzinfo=ZONA_LOCAL)
        return end + timedelta(days=3)
    # Solo referencia de visibilidad: fin del día de salida + tres días completos.
    day = viaje.fecha_salida.replace(hour=0, minute=0, second=0, microsecond=0, tzinfo=ZONA_LOCAL)
    return day + timedelta(days=4)


def visible_administracion(viaje, now=None):
    return (now or datetime.now(timezone.utc)) < limite_visibilidad(viaje)


def filtro_visible(now=None):
    reference = func.coalesce(Viaje.fecha_finalizacion,
        func.timezone('America/Costa_Rica', func.date_trunc('day', Viaje.fecha_salida) + text("INTERVAL '1 day'")))
    return reference + text("INTERVAL '3 days'") > (now or datetime.now(timezone.utc))


def admite_ventas(viaje):
    return viaje.estado == 'activo' and viaje.fecha_finalizacion is None and viaje.fecha_salida >= datetime.now(ZONA_LOCAL).replace(tzinfo=None)

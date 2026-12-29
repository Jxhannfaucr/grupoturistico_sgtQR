from decimal import Decimal
from sqlalchemy import func, cast, Numeric
from app.models.abono import AbonoMovimiento, AbonoCorreccion


def monto_efectivo(movimiento):
    return Decimal(str(movimiento.monto)) + sum((c.monto_nuevo-c.monto_anterior for c in movimiento.correcciones), Decimal(0))


def total_abonado(db, plan_id):
    original = db.query(func.coalesce(func.sum(cast(AbonoMovimiento.monto,Numeric)),0)).filter(AbonoMovimiento.plan_id==plan_id).scalar()
    ajustes = db.query(func.coalesce(func.sum(AbonoCorreccion.monto_nuevo-AbonoCorreccion.monto_anterior),0)).filter(AbonoCorreccion.plan_id==plan_id).scalar()
    return Decimal(str(original)) + Decimal(str(ajustes))

"""Regresiones de KPI con PostgreSQL aislado y datos exclusivamente simulados."""
from datetime import datetime, timedelta
import pytest

from test_capacity import trip, plan, pay, token, selection
from app.core.config import ZONA_LOCAL
from app.models.viaje import Viaje
from app.models.abono import AbonoPlan, AbonoMovimiento, EstadoAbonoPlan
from app.models.ticket import Ticket
from app.services.abono_service import corregir_pago
from app.schemas.abono import AbonoCorreccionCreate
from app.services.ticket_service import reservar_asientos, cancelar_ticket, escanear_ticket
import app.services.stats_service as stats
import app.services.visibilidad_service as visibility


def clock(monkeypatch, instant):
    class Clock(datetime):
        @classmethod
        def now(cls, tz=None):
            return instant.astimezone(tz) if tz else instant.replace(tzinfo=None)
    monkeypatch.setattr(stats, 'datetime', Clock)
    monkeypatch.setattr(visibility, 'datetime', Clock)


def test_balance_excludes_expired_and_cancelled_trips_preserves_history(db, monkeypatch):
    clock(monkeypatch, datetime(2027, 1, 15, 12, tzinfo=ZONA_LOCAL))
    future, grace, old, cancelled = [trip(db, 1) for _ in range(4)]
    for vid in [future, grace, old, cancelled]:
        pid = plan(db, vid, 1, total=100).id
        pay(db, pid, 25)
    db.get(Viaje, grace).fecha_salida = datetime(2027, 1, 12, 3, 30)
    db.get(Viaje, old).fecha_salida = datetime(2027, 1, 11, 3, 30)
    db.get(Viaje, cancelled).estado = 'cancelado'
    for movement in db.query(AbonoMovimiento):
        movement.fecha = datetime(2027, 1, 13, 8)
    db.commit()
    before = stats.obtener_stats_dashboard(db)
    assert before['saldo_pendiente_abonos'] == 150
    assert db.query(AbonoPlan).count() == db.query(AbonoMovimiento).count() == 4
    assert all(p.estado == EstadoAbonoPlan.ACTIVO for p in db.query(AbonoPlan))
    assert before['ingresos_mes_actual'] == 75
    assert before['abonos_mes_viajes_cancelados'] == 25
    assert before['viajes_activos'] == 1


@pytest.mark.parametrize('real_end', [False, True])
def test_balance_exact_grace_boundary_and_real_end_priority(db, monkeypatch, real_end):
    vid = trip(db, 1); plan(db, vid, 1, total=100)
    v = db.get(Viaje, vid); v.fecha_salida = datetime(2027, 1, 10, 3, 30)
    if real_end:
        v.fecha_finalizacion = datetime(2027, 1, 12, 18, tzinfo=ZONA_LOCAL)
        limit = datetime(2027, 1, 15, 18, tzinfo=ZONA_LOCAL)
    else:
        limit = datetime(2027, 1, 14, 0, tzinfo=ZONA_LOCAL)
    db.commit()
    clock(monkeypatch, limit - timedelta(microseconds=1))
    assert stats.obtener_stats_dashboard(db)['saldo_pendiente_abonos'] == 100
    clock(monkeypatch, limit)
    assert stats.obtener_stats_dashboard(db)['saldo_pendiente_abonos'] == 0
    assert db.query(AbonoPlan).one().estado == EstadoAbonoPlan.ACTIVO


def test_balance_uses_effective_payment_after_correction(db, monkeypatch):
    vid = trip(db, 1); pid = plan(db, vid, 1, total=100).id; pay(db, pid, 25)
    mid = db.query(AbonoMovimiento).one().id
    corregir_pago(db, pid, mid, AbonoCorreccionCreate(monto_anterior=25, monto_nuevo=20,
        motivo='Error de digitación confirmado', confirmado=True, operacion_id='dashboard-adjustment-0001'))
    db.get(Viaje, vid).fecha_salida = datetime(2027, 1, 12, 3, 30); db.commit()
    clock(monkeypatch, datetime(2027, 1, 15, 12, tzinfo=ZONA_LOCAL))
    assert stats.obtener_stats_dashboard(db)['saldo_pendiente_abonos'] == 80
    assert db.query(AbonoMovimiento).one().monto == 25


def test_tickets_month_excludes_cancelled_trip_but_retains_finished_trip(db, monkeypatch):
    live, cancelled = trip(db, 3), trip(db, 2)
    code = token(db, live, 3).codigo
    issued = reservar_asientos(db, code, selection(1, 2, 3)).tickets
    cancelar_ticket(db, issued[2].ticket_id)
    escanear_ticket(db, issued[0].qr_hash)
    reservar_asientos(db, token(db, cancelled, 2).codigo, selection(1, 2))
    finished = db.get(Viaje, live)
    finished.fecha_salida = datetime(2027, 1, 1, 3, 30)
    finished.fecha_finalizacion = datetime(2027, 1, 2, 18, tzinfo=ZONA_LOCAL)
    db.get(Viaje, cancelled).estado = 'cancelado'
    for ticket in db.query(Ticket): ticket.creado_en = datetime(2027, 1, 3, 8)
    db.commit(); clock(monkeypatch, datetime(2027, 1, 15, 12, tzinfo=ZONA_LOCAL))
    result = stats.obtener_stats_dashboard(db)
    assert result['tickets_mes_actual'] == 2
    assert result['viajes_activos'] == 0
    assert db.query(Ticket).count() == 5


def test_tickets_month_cr_boundaries_and_next_month_excluded(db, monkeypatch):
    vid = trip(db, 4)
    reservar_asientos(db, token(db, vid, 4).codigo, selection(1, 2, 3, 4))
    clock(monkeypatch, datetime(2027, 1, 15, 12, tzinfo=ZONA_LOCAL))
    begin, end = stats._inicio_mes_utc(), stats._fin_mes_utc()
    assert begin == datetime(2027, 1, 1, 6) and end == datetime(2027, 2, 1, 6)
    dates = [begin-timedelta(microseconds=1), begin, end-timedelta(microseconds=1), end]
    for ticket, date in zip(db.query(Ticket).order_by(Ticket.id), dates): ticket.creado_en=date
    db.commit()
    assert stats.obtener_stats_dashboard(db)['tickets_mes_actual'] == 2

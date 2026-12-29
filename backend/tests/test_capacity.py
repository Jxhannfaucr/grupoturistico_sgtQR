"""Integración sobre PostgreSQL efímero: sin .env, correos ni datos reales."""
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timedelta, timezone
from threading import Barrier
import uuid
import pytest
from fastapi import HTTPException
from sqlalchemy import text
from sqlalchemy.exc import IntegrityError
from conftest import Session, engine
from app.models.bus import Bus
from app.models.viaje import Viaje
from app.models.asiento import Asiento, EstadoAsiento
from app.models.ticket import Ticket, EstadoTicket
from app.models.token import Token
from app.models.abono import AbonoPlan, AbonoMovimiento, EstadoAbonoPlan
from app.models.asientos_bloqueados import AsientoBloqueado
from app.models.inventario import InventarioEvento
from app.schemas.token import TokenCreate, TokenUpdate
from app.schemas.abono import AbonoPlanCreate, AbonoMovimientoCreate
from app.schemas.ticket import ReservarRequest
from app.services.token_service import crear_token, actualizar_token, eliminar_token
from app.services.abono_service import crear_plan, registrar_pago, cancelar_plan, vincular_lote
from app.services.ticket_service import reservar_asientos, cancelar_ticket, escanear_ticket, obtener_info_lote, unavailable_numbers
from app.services.capacidad_service import snapshot
from app.services.stats_service import obtener_stats_dashboard
from app.routes.viajes import _bloquear, _liberar, BloqueoRequest


def trip(db, capacity=65):
    bus = Bus(nombre="Bus de prueba", capacidad_total=capacity, tipo_plantilla="2x2_estandar")
    db.add(bus); db.flush()
    v = Viaje(nombre="Viaje simulado", fecha_salida=datetime.now() + timedelta(days=90),
              hora_salida=datetime.now().time(), lugar_abordaje="Punto simulado", precio=100,
              bus_id=bus.id, estado="activo")
    db.add(v); db.flush()
    db.add_all([Asiento(viaje_id=v.id, numero=str(n), estado=EstadoAsiento.DISPONIBLE) for n in range(1, capacity+1)])
    db.commit()
    return v.id


def token(db, vid, n):
    return crear_token(db, TokenCreate(viaje_id=vid, capacidad_total=n, cliente="Cliente simulado"))


def plan(db, vid, n=2, total=100):
    return crear_plan(db, AbonoPlanCreate(viaje_id=vid, cliente_nombre="Cliente simulado", cantidad_asientos_proyectados=n, precio_total=total))


def selection(*numbers, op=None, session=None):
    return ReservarRequest(asientos=[{"numero_asiento": str(n), "nombre_pasajero": "Pasajero simulado"} for n in numbers], operacion_id=op or uuid.uuid4().hex, session_id=session)


def pay(db, pid, amount, op=None):
    return registrar_pago(db, pid, AbonoMovimientoCreate(monto=amount, operacion_id=op or uuid.uuid4().hex))


def rejects(call, status=409):
    with pytest.raises(HTTPException) as error: call()
    assert error.value.status_code == status


def race(*actions):
    barrier = Barrier(len(actions))
    def run(action):
        with Session() as session:
            barrier.wait(timeout=10)
            try: return (200, action(session))
            except HTTPException as e: return (e.status_code, None)
    with ThreadPoolExecutor(max_workers=len(actions)) as pool:
        return list(pool.map(run, actions))


def test_direct_full_capacity_all_65_normal(db):
    vid = trip(db)
    t = token(db, vid, 65); code = t.codigo
    assert snapshot(db, vid).comprometidos == 65
    rejects(lambda: token(db, vid, 1))
    result = reservar_asientos(db, code, selection(*range(1,66)))
    assert len(result.tickets) == 65
    assert {"5","6","7","8"} <= {t.numero_asiento for t in result.tickets}
    state = snapshot(db, vid)
    assert (state.capacidad, state.vendidos, state.comprometidos, state.disponibles, state.pendientes) == (65,65,65,0,0)
    assert not state.incidencias


def test_plan_payment_token_emission_never_double_counted(db):
    vid = trip(db, 3); p = plan(db, vid, 2); pid = p.id
    assert snapshot(db, vid).comprometidos == 2
    assert pay(db, pid, 40)[1] is None
    p, t = pay(db, pid, 60)
    assert p.estado == EstadoAbonoPlan.COMPLETADO
    assert t.capacidad_total == 2
    assert snapshot(db, vid).comprometidos == 2
    reservar_asientos(db, t.codigo, selection(1))
    state = snapshot(db, vid)
    assert (state.vendidos, state.pendientes, state.comprometidos) == (1,1,2)
    token(db, vid, 1)
    stats = obtener_stats_dashboard(db)
    assert (stats["asientos_vendidos"], stats["asientos_abonados"], stats["capacidad_total"]) == (1,2,3)
    assert stats["ocupacion_global_porcentaje"] == 100
    rejects(lambda: plan(db, vid, 1))


def test_cancel_reissue_history_qr_and_commitment(db):
    vid = trip(db, 2); t = token(db, vid, 2); code=t.codigo; tid=t.id
    first = reservar_asientos(db, code, selection(1, op="emision-original-0001")).tickets[0]
    cancelar_ticket(db, first.ticket_id)
    cancelar_ticket(db, first.ticket_id)  # Reintento no resta dos veces.
    assert snapshot(db, vid).comprometidos == 2
    assert snapshot(db, vid).vendidos == 0
    assert "1" not in unavailable_numbers(db, vid)
    second = reservar_asientos(db, code, selection(1, op="emision-reemplazo-0001")).tickets[0]
    cancelar_ticket(db, first.ticket_id)  # No debe liberar el asiento del reemplazo.
    assert "1" in unavailable_numbers(db, vid)
    assert db.get(Token,tid).capacidad_usada == 1
    assert first.qr_hash != second.qr_hash
    assert db.query(Ticket).count() == 2
    assert len(db.query(Asiento).filter_by(viaje_id=vid, numero="1").one().tickets) == 2
    assert escanear_ticket(db, first.qr_hash)["motivo"] == "cancelled"
    rejects(lambda: eliminar_token(db, tid))
    cancelar_ticket(db, second.ticket_id)
    eliminar_token(db, tid, "Compra cancelada por el administrador")
    eliminar_token(db, tid, "Reintento confirmado por administrador")
    assert snapshot(db, vid).comprometidos == 0
    assert db.query(Ticket).count() == 2 and db.get(Token,tid)
    rejects(lambda: reservar_asientos(db, code, selection(2)))
    token(db, vid, 2)


def test_payment_idempotency_and_overpayment(db):
    vid=trip(db,2); pid=plan(db,vid).id
    _, t=pay(db,pid,100,"pago-unico-prueba-0001"); tid=t.id
    _, repeat=pay(db,pid,100,"pago-unico-prueba-0001")
    assert repeat.id==tid and db.query(AbonoMovimiento).count()==1 and db.query(Token).count()==1
    rejects(lambda: pay(db,pid,90,"pago-unico-prueba-0001"))
    rejects(lambda: pay(db,pid,1))


def test_overpayment_leaves_no_movement(db):
    vid=trip(db,2); pid=plan(db,vid).id
    pay(db,pid,60)
    rejects(lambda: pay(db,pid,41))
    assert db.query(AbonoMovimiento).count()==1 and db.query(Token).count()==0


def test_payment_failure_rolls_back_every_stage(db,monkeypatch):
    import app.services.abono_service as service
    vid=trip(db,2); pid=plan(db,vid).id
    def fail(*args,**kwargs): raise RuntimeError("fallo simulado antes del commit")
    monkeypatch.setattr(service,"audit",fail)
    with pytest.raises(RuntimeError): pay(db,pid,100)
    assert db.query(Token).count()==0 and db.query(AbonoMovimiento).count()==0
    p=db.get(AbonoPlan,pid)
    assert p.estado==EstadoAbonoPlan.ACTIVO and p.token_id is None


def test_cancel_plan_preserves_payments_and_release_only_once(db):
    vid=trip(db,2); pid=plan(db,vid).id
    pay(db,pid,40)
    cancelar_plan(db,pid,"Cancelación confirmada por administrador")
    cancelar_plan(db,pid,"Reintento confirmado por administrador")
    assert db.query(AbonoMovimiento).one().monto==40
    assert snapshot(db,vid).comprometidos==0
    rejects(lambda: pay(db,pid,60))
    token(db,vid,2)


def test_completed_plan_cancel_requires_cancel_all_tickets(db):
    vid=trip(db,2); pid=plan(db,vid).id
    _,t=pay(db,pid,100); tid=t.id
    issued=reservar_asientos(db,t.codigo,selection(1,2))
    rejects(lambda: cancelar_plan(db,pid))
    rejects(lambda: eliminar_token(db,tid))
    for item in issued.tickets: cancelar_ticket(db,item.ticket_id)
    assert snapshot(db,vid).comprometidos==2
    cancelar_plan(db,pid)
    assert snapshot(db,vid).comprometidos==0 and db.get(Token,tid).cancelado_en
    assert db.query(AbonoMovimiento).count()==1 and db.query(Ticket).count()==2


def test_no_heuristic_dedup_and_explicit_link(db):
    vid=trip(db,4); p=plan(db,vid); pid=p.id; t=token(db,vid,2); tid=t.id
    assert p.cliente_nombre==t.cliente
    assert snapshot(db,vid).comprometidos==4
    vincular_lote(db,pid,tid,"Administrador confirmó misma compra con comprobante", titularidad_confirmada=True)
    assert snapshot(db,vid).comprometidos==2
    _,paid_token=pay(db,pid,100)
    assert paid_token.id==tid and db.query(Token).count()==1


def test_legacy_plan_quantity_mismatch_conservative_and_manual_resize(db):
    vid=trip(db,3); p=plan(db,vid); pid=p.id
    t=token(db,vid,1); tid=t.id
    p.token_id=tid; p.estado=EstadoAbonoPlan.COMPLETADO; db.commit()
    state=snapshot(db,vid)
    assert state.comprometidos==2 and f"plan:{pid}:cantidad" in state.incidencias
    actualizar_token(db,tid,TokenUpdate(capacidad_total=2,motivo="Ajuste de derechos confirmado por administrador"))
    assert snapshot(db,vid).comprometidos==2 and not snapshot(db,vid).incidencias


def test_link_rejects_cross_trip_quantity_and_second_plan(db):
    vid=trip(db,6); pid=plan(db,vid).id; second=plan(db,vid).id; tid=token(db,vid,2).id
    foreign=token(db,trip(db,2),2).id
    rejects(lambda: vincular_lote(db,pid,foreign,"Confirmación simulada del administrador", titularidad_confirmada=True))
    vincular_lote(db,pid,tid,"Confirmación simulada del administrador", titularidad_confirmada=True)
    rejects(lambda: vincular_lote(db,second,tid,"Confirmación simulada del administrador", titularidad_confirmada=True))
    rejects(lambda: actualizar_token(db,tid,TokenUpdate(capacidad_total=1,motivo="Ajuste de derechos confirmado por administrador")))


def test_grow_shrink_with_active_tickets_and_capacity(db):
    vid=trip(db,3); t=token(db,vid,2); tid=t.id; code=t.codigo
    token(db,vid,1)
    rejects(lambda: actualizar_token(db,tid,TokenUpdate(capacidad_total=3,motivo="Ajuste de derechos confirmado por administrador")))
    reservar_asientos(db,code,selection(1,2))
    rejects(lambda: actualizar_token(db,tid,TokenUpdate(capacidad_total=1,motivo="Ajuste de derechos confirmado por administrador")))
    first=db.query(Ticket).filter_by(token_id=tid).first().id
    cancelar_ticket(db,first)
    actualizar_token(db,tid,TokenUpdate(capacidad_total=1,motivo="Ajuste de derechos confirmado por administrador"))
    assert snapshot(db,vid).comprometidos==2


def test_emission_idempotency_payload_and_cancelled_receipt(db):
    vid=trip(db,2); code=token(db,vid,2).codigo
    data=selection(1,op="misma-emision-prueba-01")
    one=reservar_asientos(db,code,data)
    assert reservar_asientos(db,code,data)==one
    rejects(lambda: reservar_asientos(db,code,selection(2,op=data.operacion_id)))
    assert db.query(Ticket).count()==1
    cancelar_ticket(db,one.tickets[0].ticket_id)
    rejects(lambda: reservar_asientos(db,code,data))
    assert db.query(Ticket).count()==1


def test_multi_seat_failure_atomic_and_duplicate_selection(db):
    vid=trip(db,3); code=token(db,vid,3).codigo
    reservar_asientos(db,code,selection(2))
    rejects(lambda: reservar_asientos(db,code,selection(1,2)))
    rejects(lambda: reservar_asientos(db,code,selection(1,1)),422)
    rejects(lambda: reservar_asientos(db,code,selection(99)),404)
    assert db.query(Ticket).count()==1 and db.query(Token).one().capacidad_usada==1
    assert "1" not in unavailable_numbers(db,vid)


def test_holds_expiry_ownership_and_both_checkout_paths(db):
    vid=trip(db,3); code=token(db,vid,3).codigo
    req=BloqueoRequest(numero_asiento="1",session_id="sesion-unica")
    _bloquear(db,vid,req)
    rejects(lambda: reservar_asientos(db,code,selection(1)))
    rejects(lambda: _bloquear(db,vid,BloqueoRequest(numero_asiento="1",session_id="otra-sesion")))
    rejects(lambda: reservar_asientos(db,code,selection(2,session=req.session_id),require_hold=True))
    assert reservar_asientos(db,code,selection(1,session=req.session_id),require_hold=True).tickets
    _bloquear(db,vid,BloqueoRequest(numero_asiento="2",session_id="otra-sesion"))
    hold=db.query(AsientoBloqueado).one(); hold.expira_en=datetime.now(timezone.utc)-timedelta(seconds=1); db.commit()
    assert "2" not in unavailable_numbers(db,vid)
    reservar_asientos(db,code,selection(2))
    assert db.query(AsientoBloqueado).count()==0


def test_mismatch_counter_fails_closed_without_writes(db):
    vid=trip(db,2); t=token(db,vid,2); code=t.codigo; t.capacidad_usada=1; db.commit()
    assert snapshot(db,vid).incidencias
    rejects(lambda: reservar_asientos(db,code,selection(1)))
    assert db.query(Ticket).count()==0


def test_capacity_map_mismatch_and_closed_trip(db):
    vid=trip(db,2); code=token(db,vid,1).codigo
    v=db.get(Viaje,vid); v.bus.capacidad_total=3; db.commit()
    rejects(lambda: token(db,vid,1))
    v=db.get(Viaje,vid); v.estado="cancelado"; db.commit()
    rejects(lambda: reservar_asientos(db,code,selection(1)))
    rejects(lambda: obtener_info_lote(db,code))
    rejects(lambda: plan(db,vid,1))


def test_unique_live_ticket_index_independent_of_application(db):
    vid=trip(db,2); t=token(db,vid,2); tid=t.id
    result=reservar_asientos(db,t.codigo,selection(1))
    seat=db.query(Asiento).filter_by(viaje_id=vid,numero="1").one().id
    db.add(Ticket(asiento_id=seat,token_id=tid,nombre_pasajero="Otro simulado",qr_hash=uuid.uuid4().hex,estado=EstadoTicket.VALIDO))
    with pytest.raises(IntegrityError): db.commit()
    db.rollback()
    assert db.query(Ticket).count()==1
    cancelar_ticket(db,result.tickets[0].ticket_id)
    db.add(Ticket(asiento_id=seat,token_id=tid,nombre_pasajero="Otro simulado",qr_hash=uuid.uuid4().hex,estado=EstadoTicket.VALIDO))
    db.commit()
    assert db.query(Ticket).count()==2


def test_scan_cancel_race_cannot_revive_cancelled_qr(db):
    vid=trip(db,1); result=reservar_asientos(db,token(db,vid,1).codigo,selection(1)).tickets[0]
    outcomes=race(lambda s: escanear_ticket(s,result.qr_hash),lambda s: cancelar_ticket(s,result.ticket_id))
    db.expire_all(); ticket=db.get(Ticket,result.ticket_id)
    assert ticket.estado in (EstadoTicket.CANCELADO,EstadoTicket.USADO)
    if ticket.estado==EstadoTicket.USADO:
        assert sorted(status for status,_ in outcomes)==[200,409]
        rejects(lambda: cancelar_ticket(db,result.ticket_id))
    else: assert escanear_ticket(db,result.qr_hash)["motivo"]=="cancelled"


def test_concurrent_new_commitments_never_oversell(db):
    vid=trip(db,1)
    outcomes=race(lambda s: token(s,vid,1).id,lambda s: plan(s,vid,1).id)
    assert sorted(status for status,_ in outcomes)==[200,409]
    db.expire_all(); assert snapshot(db,vid).comprometidos==1


def test_concurrent_tokens_never_oversell(db):
    vid=trip(db,3)
    outcomes=race(*[lambda s: token(s,vid,2).id for _ in range(4)])
    assert sorted(status for status,_ in outcomes)==[200,409,409,409]
    db.expire_all(); assert snapshot(db,vid).comprometidos==2


def test_concurrent_same_seat_different_tokens(db):
    vid=trip(db,2); a=token(db,vid,1).codigo; b=token(db,vid,1).codigo
    outcomes=race(lambda s: reservar_asientos(s,a,selection(1)),lambda s: reservar_asientos(s,b,selection(1)))
    assert sorted(status for status,_ in outcomes)==[200,409]
    assert db.query(Ticket).count()==1


def test_concurrent_token_remaining_use(db):
    vid=trip(db,2); code=token(db,vid,1).codigo
    outcomes=race(lambda s: reservar_asientos(s,code,selection(1)),lambda s: reservar_asientos(s,code,selection(2)))
    assert sorted(status for status,_ in outcomes)==[200,409]
    assert db.query(Ticket).count()==1


def test_concurrent_same_payment_operation_creates_one_token(db):
    vid=trip(db,2); pid=plan(db,vid).id
    outcomes=race(*[lambda s: pay(s,pid,100,"pago-concurrente-prueba-01")[0].id for _ in range(3)])
    assert all(status==200 for status,_ in outcomes)
    assert db.query(AbonoMovimiento).count()==1 and db.query(Token).count()==1
    assert snapshot(db,vid).comprometidos==2


def test_concurrent_emission_retry_no_duplicates(db):
    vid=trip(db,2); code=token(db,vid,2).codigo; data=selection(1,2,op="emision-concurrente-prueba-01")
    outcomes=race(*[lambda s: reservar_asientos(s,code,data) for _ in range(3)])
    assert all(status==200 for status,_ in outcomes)
    assert db.query(Ticket).count()==2 and db.query(Token).one().capacidad_usada==2


def test_dashboard_snapshot_stays_consistent_during_stage_transitions(db):
    vid=trip(db,2); pid=plan(db,vid).id
    def writer(s):
        _,t=pay(s,pid,100)
        reservar_asientos(s,t.codigo,selection(1,2))
    def reader(s):
        counts=[]
        for _ in range(12):
            state=snapshot(s,vid); counts.append(state.comprometidos); s.commit()
        return counts
    outcomes=race(writer,reader)
    assert all(status==200 for status,_ in outcomes)
    assert outcomes[1][1]==[2]*12


def test_legacy_cross_trip_plan_not_cancelled_or_paid_automatically(db):
    first=trip(db,2); second=trip(db,2)
    pid=plan(db,first).id; tid=token(db,second,2).id
    p=db.get(AbonoPlan,pid); p.token_id=tid; db.commit()
    rejects(lambda: cancelar_plan(db,pid))
    rejects(lambda: pay(db,pid,50))
    assert db.get(AbonoPlan,pid).estado==EstadoAbonoPlan.ACTIVO
    assert db.get(Token,tid).cancelado_en is None
    assert db.query(AbonoMovimiento).count()==0
    assert snapshot(db,first).comprometidos==2
    assert snapshot(db,second).comprometidos==2


def test_concurrent_hold_and_checkout_never_both_win(db):
    vid=trip(db,1); code=token(db,vid,1).codigo
    outcomes=race(lambda s: _bloquear(s,vid,BloqueoRequest(numero_asiento="1",session_id="otra-sesion")),
                  lambda s: reservar_asientos(s,code,selection(1)))
    assert sorted(status for status,_ in outcomes)==[200,409]
    assert db.query(Ticket).count()+db.query(AsientoBloqueado).count()==1


def test_concurrent_commercial_cancel_and_emission(db):
    vid=trip(db,1); t=token(db,vid,1); tid=t.id; code=t.codigo
    outcomes=race(lambda s: eliminar_token(s,tid),lambda s: reservar_asientos(s,code,selection(1)))
    assert sorted(status for status,_ in outcomes)==[200,409]
    db.expire_all(); state=snapshot(db,vid)
    if db.get(Token,tid).cancelado_en: assert state.vendidos==state.comprometidos==0
    else: assert state.vendidos==state.comprometidos==1

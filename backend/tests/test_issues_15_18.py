from datetime import datetime, timedelta, timezone
from decimal import Decimal
import uuid
import pytest
from fastapi import HTTPException
from sqlalchemy import select
from conftest import Session
from test_capacity import trip,token,plan,pay,selection,rejects,race
from test_migration_api import client
from app.core.config import ZONA_LOCAL
from app.models.viaje import Viaje
from app.models.abono import AbonoPlan,AbonoMovimiento,AbonoCorreccion,EstadoAbonoPlan
from app.models.token import Token
from app.models.ticket import Ticket
from app.services.abono_service import corregir_pago,formatear_plan,cancelar_plan,listar_planes
from app.services.pagos_service import total_abonado
from app.services.ticket_service import reservar_asientos,cancelar_ticket,listar_tickets,listar_tickets_escaneados,escanear_ticket
from app.services.token_service import listar_tokens
from app.services.capacidad_service import snapshot
from app.services.stats_service import obtener_stats_dashboard,_inicio_mes_utc,_fin_mes_utc
from app.services.visibilidad_service import limite_visibilidad,visible_administracion,filtro_visible
from app.schemas.abono import AbonoCorreccionCreate


def correction(before,after,op=None,**kwargs):
    return AbonoCorreccionCreate(monto_anterior=before,monto_nuevo=after,motivo='Corrección confirmada contra comprobante',confirmado=True,operacion_id=op or uuid.uuid4().hex,**kwargs)


def test_15_completed_cancel_requires_tickets_then_release_once(db,client):
    vid=trip(db,2);pid=plan(db,vid,2).id;_,t=pay(db,pid,100);tid=t.id;code=t.codigo
    issued=reservar_asientos(db,code,selection(1))
    body={'motivo':'Cliente confirmó cancelación definitiva'}
    assert client.patch(f'/api/abonos/{pid}/cancelar',json=body).status_code==409
    assert snapshot(db,vid).comprometidos==2;db.commit()
    cancelar_ticket(db,issued.tickets[0].ticket_id)
    assert client.patch(f'/api/abonos/{pid}/cancelar',json=body).status_code==200
    db.expire_all();assert db.get(Token,tid).cancelado_en
    assert db.query(AbonoMovimiento).one().monto==100 and db.query(Ticket).count()==1
    assert snapshot(db,vid).comprometidos==0;db.commit()
    token(db,vid,2)
    assert client.patch(f'/api/abonos/{pid}/cancelar',json=body).status_code==200
    assert snapshot(db,vid).comprometidos==2
    rejects(lambda:reservar_asientos(db,code,selection(2)))


def test_16_income_excludes_cancelled_trip_not_financial_history_or_plan(db):
    v1=trip(db,6);v2=trip(db,6)
    p1=plan(db,v1,2,total=20000).id;p2=plan(db,v2,2,total=20000).id
    _,t1=pay(db,p1,20000);_,t2=pay(db,p2,20000)
    reservar_asientos(db,t1.codigo,selection(1));reservar_asientos(db,t2.codigo,selection(1))
    stats=obtener_stats_dashboard(db);assert stats['ingresos_mes_actual']==40000
    v=db.get(Viaje,v1);v.estado='cancelado';db.commit()
    stats=obtener_stats_dashboard(db)
    assert stats['ingresos_mes_actual']==20000 and stats['abonos_mes_viajes_cancelados']==20000
    assert db.query(AbonoMovimiento).count()==2
    assert db.query(Token).count()==2 and db.query(Ticket).count()==2
    # Cancelar un plan sin tiquetes no es un reembolso.
    p3=plan(db,v2,1,total=5000).id;pay(db,p3,5000);cancelar_plan(db,p3)
    assert obtener_stats_dashboard(db)['ingresos_mes_actual']==25000


def test_16_month_boundaries_and_correction_original_date(db):
    vid=trip(db,5);pid=plan(db,vid,1,total=20000).id;pay(db,pid,10000)
    m=db.query(AbonoMovimiento).one();m.fecha=_inicio_mes_utc()-timedelta(seconds=1);mid=m.id;db.commit()
    corregir_pago(db,pid,mid,correction(10000,15000))
    assert obtener_stats_dashboard(db)['ingresos_mes_actual']==0
    m=db.get(AbonoMovimiento,mid);m.fecha=_inicio_mes_utc();db.commit()
    assert obtener_stats_dashboard(db)['ingresos_mes_actual']==15000
    m=db.get(AbonoMovimiento,mid);m.fecha=_fin_mes_utc();db.commit()
    assert obtener_stats_dashboard(db)['ingresos_mes_actual']==0


def test_17_completed_reopens_preserves_original_token_and_capacity_then_reuses(db):
    vid=trip(db,2);pid=plan(db,vid,2,total=20000).id;_,t=pay(db,pid,20000);tid=t.id;code=t.codigo
    mid=db.query(AbonoMovimiento).one().id
    data=correction(20000,15000)
    p=corregir_pago(db,pid,mid,data)
    assert p.estado==EstadoAbonoPlan.ACTIVO and p.token_id==tid
    assert db.get(AbonoMovimiento,mid).monto==20000
    result=formatear_plan(p);assert result['total_abonado']==15000 and result['saldo_pendiente']==5000
    assert result['movimientos'][0]['monto_original']==20000
    assert result['movimientos'][0]['correcciones'][0]['monto_anterior']==20000
    assert snapshot(db,vid).comprometidos==2;db.commit()
    rejects(lambda:reservar_asientos(db,code,selection(1)))
    p,again=pay(db,pid,5000)
    assert p.estado==EstadoAbonoPlan.COMPLETADO and again.id==tid and again.codigo==code
    assert db.query(Token).count()==1 and snapshot(db,vid).comprometidos==2;db.commit()
    reservar_asientos(db,code,selection(1))


@pytest.mark.parametrize('used',[False,True])
def test_17_reopening_with_issued_tickets_is_blocked_atomically(db,used):
    vid=trip(db,2);pid=plan(db,vid,2,total=20000).id;_,t=pay(db,pid,20000)
    ticket=reservar_asientos(db,t.codigo,selection(1)).tickets[0]
    if used:escanear_ticket(db,ticket.qr_hash)
    mid=db.query(AbonoMovimiento).one().id
    rejects(lambda:corregir_pago(db,pid,mid,correction(20000,15000)))
    assert db.query(AbonoCorreccion).count()==0
    assert total_abonado(db,pid)==20000 and db.get(AbonoPlan,pid).estado==EstadoAbonoPlan.COMPLETADO
    assert db.query(Ticket).count()==1 and snapshot(db,vid).comprometidos==2


def test_17_chain_idempotency_expected_value_and_original_registration_retry(db):
    vid=trip(db,3);pid=plan(db,vid,1,total=20000).id;pay_op=uuid.uuid4().hex
    pay(db,pid,10000,pay_op);mid=db.query(AbonoMovimiento).one().id
    data=correction(10000,15000)
    corregir_pago(db,pid,mid,data);corregir_pago(db,pid,mid,data)
    assert db.query(AbonoCorreccion).count()==1
    pay(db,pid,10000,pay_op) # Reconoce el envío original, sin volver a sumar su monto.
    assert db.query(AbonoMovimiento).count()==1 and total_abonado(db,pid)==15000
    rejects(lambda:corregir_pago(db,pid,mid,correction(10000,16000)))
    rejects(lambda:corregir_pago(db,pid,mid,correction(15000,16000,op=data.operacion_id)))
    p=corregir_pago(db,pid,mid,correction(15000,20000))
    assert p.estado==EstadoAbonoPlan.COMPLETADO and db.query(Token).count()==1
    assert db.get(AbonoMovimiento,mid).monto==10000
    assert formatear_plan(p)['movimientos'][0]['monto']==20000
    assert obtener_stats_dashboard(db)['ingresos_mes_actual']==20000


def test_17_amount_zero_cancelled_plan_keeps_cancelled_no_refund_movement(db):
    vid=trip(db,1);pid=plan(db,vid,1,total=10000).id;_,t=pay(db,pid,10000);tid=t.id
    cancelar_plan(db,pid)
    mid=db.query(AbonoMovimiento).one().id
    p=corregir_pago(db,pid,mid,correction(10000,0))
    assert p.estado==EstadoAbonoPlan.CANCELADO and db.get(Token,tid).cancelado_en
    assert db.query(AbonoMovimiento).one().monto==10000 and total_abonado(db,pid)==0
    assert snapshot(db,vid).comprometidos==0


def test_17_permissions_confirmation_and_wrong_plan(db,client):
    from app.main import app
    from app.routes.auth import get_current_user
    from app.models.rol import Rol
    from app.models.usuarios import Usuario
    role=Rol(nombre='admin');db.add(role);db.flush()
    user=Usuario(username='correccion-simulada',password_hash='solo-prueba',rol_id=role.id);db.add(user);db.commit();uid=user.id
    vid=trip(db,3);pid=plan(db,vid,1,total=20000).id;other=plan(db,vid,1).id;pay(db,pid,10000)
    mid=db.query(AbonoMovimiento).one().id;body=correction(10000,15000).model_dump(mode='json')
    url=f'/api/abonos/{pid}/pagos/{mid}/correcciones'
    app.dependency_overrides[get_current_user]=lambda:{'id':uid,'rol':'operador'}
    assert client.post(url,json=body).status_code==403
    app.dependency_overrides[get_current_user]=lambda:{'id':uid,'rol':'admin'}
    assert client.post(url,json={**body,'confirmado':False}).status_code==422
    assert client.post(url,json={**body,'motivo':' '*12}).status_code==422
    assert client.post(url,json={**body,'actor_id':999}).status_code==422
    assert client.post(f'/api/abonos/{other}/pagos/{mid}/correcciones',json=body).status_code==404
    assert client.post(url,json={**body,'monto_nuevo':'NaN'}).status_code==422
    assert client.post(url,json=body).status_code==201
    c=db.query(AbonoCorreccion).one();assert c.actor_id==uid and c.motivo==body['motivo']


def test_17_race_two_corrections_one_wins(db):
    vid=trip(db,2);pid=plan(db,vid,1,total=20000).id;pay(db,pid,10000);mid=db.query(AbonoMovimiento).one().id
    a=correction(10000,15000);b=correction(10000,17000)
    result=race(lambda s:corregir_pago(s,pid,mid,a).id,lambda s:corregir_pago(s,pid,mid,b).id)
    assert sorted(status for status,_ in result)==[200,409]
    assert db.query(AbonoCorreccion).count()==1 and db.query(AbonoMovimiento).one().monto==10000


def test_17_payment_races_correction_never_duplicate_token(db):
    vid=trip(db,2);pid=plan(db,vid,1,total=20000).id;pay(db,pid,15000);mid=db.query(AbonoMovimiento).one().id
    result=race(lambda s:pay(s,pid,5000)[0].id,lambda s:corregir_pago(s,pid,mid,correction(15000,10000)).id)
    assert all(status==200 for status,_ in result)
    db.expire_all();assert total_abonado(db,pid)==15000
    assert db.get(AbonoPlan,pid).estado==EstadoAbonoPlan.ACTIVO
    assert db.query(Token).count()<=1 and snapshot(db,vid).comprometidos==1


def test_17_rolls_back_adjustment_and_token_on_failure(db,monkeypatch):
    import app.services.abono_service as service
    vid=trip(db,1);pid=plan(db,vid,1,total=20000).id;pay(db,pid,10000);mid=db.query(AbonoMovimiento).one().id
    def fail(*args,**kwargs):raise RuntimeError('fallo aislado antes de confirmar')
    monkeypatch.setattr(service,'audit',fail)
    with pytest.raises(RuntimeError):corregir_pago(db,pid,mid,correction(10000,20000))
    assert db.query(AbonoCorreccion).count()==0 and db.query(Token).count()==0 and total_abonado(db,pid)==10000


def test_17_decimal_precision(db):
    vid=trip(db,1);pid=plan(db,vid,1,total=.3).id;pay(db,pid,.1);pay(db,pid,.2)
    assert total_abonado(db,pid)==Decimal('.3')
    mid=db.query(AbonoMovimiento).order_by(AbonoMovimiento.id).first().id
    corregir_pago(db,pid,mid,correction(.1,.05))
    assert total_abonado(db,pid)==Decimal('.25')


def test_17_historical_overpayment_corrected_without_touching_issued_tickets(db):
    vid=trip(db,2);pid=plan(db,vid,2,total=20000).id;_,t=pay(db,pid,20000)
    issued=reservar_asientos(db,t.codigo,selection(1)).tickets[0]
    # Simular únicamente en PostgreSQL aislado el error legado, previo a las validaciones.
    m=db.query(AbonoMovimiento).one();m.monto=25000;mid=m.id;db.commit()
    p=corregir_pago(db,pid,mid,correction(25000,20000))
    assert p.estado==EstadoAbonoPlan.COMPLETADO and p.token_id==t.id
    assert db.query(Ticket).one().qr_hash==issued.qr_hash
    assert db.get(AbonoMovimiento,mid).monto==25000 and total_abonado(db,pid)==20000
    assert snapshot(db,vid).comprometidos==2


def test_17_historical_financial_correction_cannot_reopen_trip_or_create_token(db):
    vid=trip(db,2);pid=plan(db,vid,1,total=20000).id;pay(db,pid,10000)
    m=db.query(AbonoMovimiento).one();mid=m.id
    v=db.get(Viaje,vid);v.fecha_finalizacion=datetime.now(timezone.utc);db.commit()
    p=corregir_pago(db,pid,mid,correction(10000,20000))
    assert p.estado==EstadoAbonoPlan.COMPLETADO and p.token_id is None
    assert db.query(Token).count()==0 and db.query(Ticket).count()==0
    assert snapshot(db,vid).comprometidos==1
    assert db.get(Viaje,vid).fecha_finalizacion is not None
    rejects(lambda:token(db,vid,1))


def test_18_calendar_fallback_cr_all_filters_boundary_and_archive(db,client,monkeypatch):
    import app.services.visibilidad_service as visibility
    anchor=datetime(2026,12,30,23,59,59,tzinfo=ZONA_LOCAL)
    class Clock(datetime):
        @classmethod
        def now(cls,tz=None):return anchor.astimezone(tz) if tz else anchor.replace(tzinfo=None)
    monkeypatch.setattr(visibility,'datetime',Clock)
    vid=trip(db,2);code=token(db,vid,2).codigo
    issued=reservar_asientos(db,code,selection(1)).tickets[0];escanear_ticket(db,issued.qr_hash)
    v=db.get(Viaje,vid);v.fecha_salida=datetime(2026,12,27,3,30);db.commit()
    assert limite_visibilidad(v)==datetime(2026,12,31,tzinfo=ZONA_LOCAL)
    assert visible_administracion(v)
    for path in ['/api/tokens/','/api/tickets','/api/tickets/escaneados','/api/viajes/']:
        assert len(client.get(path).json())==1
    rejects(lambda:reservar_asientos(db,code,selection(2)))
    rejects(lambda:token(db,vid,1))
    anchor=datetime(2026,12,31,tzinfo=ZONA_LOCAL)
    assert not visible_administracion(v)
    for path in ['/api/tokens/','/api/tickets','/api/tickets/escaneados','/api/viajes/']:
        assert client.get(path).json()==[]
        assert len(client.get(path,params={'incluir_pasados':True}).json())==1
    assert db.query(Ticket).count()==1


def test_18_real_end_has_priority_sql_and_python_match(db):
    vid=trip(db,3);v=db.get(Viaje,vid);v.fecha_salida=datetime(2026,12,27,3,30)
    v.fecha_finalizacion=datetime(2026,12,30,18,tzinfo=ZONA_LOCAL);db.commit()
    for moment,want in [(datetime(2027,1,2,17,59,59,tzinfo=ZONA_LOCAL),True),(datetime(2027,1,2,18,tzinfo=ZONA_LOCAL),False)]:
        assert visible_administracion(v,moment)==want
        assert bool(db.query(Viaje).filter(Viaje.id==vid,filtro_visible(moment)).count())==want


def test_18_abonos_grace_does_not_enable_payment_or_sales(db,client,monkeypatch):
    import app.services.visibilidad_service as visibility
    anchor=datetime(2026,12,28,18,tzinfo=ZONA_LOCAL)
    class Clock(datetime):
        @classmethod
        def now(cls,tz=None):return anchor.astimezone(tz) if tz else anchor.replace(tzinfo=None)
    monkeypatch.setattr(visibility,'datetime',Clock)
    vid=trip(db,2);pid=plan(db,vid,1).id
    v=db.get(Viaje,vid);v.fecha_salida=datetime(2026,12,27,3,30);db.commit()
    assert len(client.get('/api/abonos/').json())==1
    rejects(lambda:pay(db,pid,100))
    v=db.get(Viaje,vid);v.fecha_finalizacion=datetime(2026,12,28,12,tzinfo=ZONA_LOCAL);db.commit()
    assert len(client.get('/api/abonos/').json())==1
    assert client.get(f'/api/viajes/{vid}').json()['admite_ventas'] is False
    anchor=datetime(2027,1,1,12,tzinfo=ZONA_LOCAL)
    assert client.get('/api/abonos/').json()==[]
    assert len(client.get('/api/abonos/?incluir_pasados=true').json())==1


def test_18_real_ended_trip_blocks_scan_even_if_status_active(db):
    vid=trip(db,1);code=token(db,vid,1).codigo;t=reservar_asientos(db,code,selection(1)).tickets[0]
    v=db.get(Viaje,vid);v.fecha_finalizacion=datetime.now(timezone.utc);db.commit()
    assert escanear_ticket(db,t.qr_hash)['valido'] is False
    rejects(lambda:reservar_asientos(db,code,selection(1)))

import logging
from datetime import datetime, timedelta, timezone
from types import SimpleNamespace
import pytest
from sqlalchemy import text
from test_capacity import trip, token, plan, selection, pay, rejects, race
from test_migration_api import client
from app.main import app
from app.routes.auth import get_current_user
from app.services.capacidad_service import cancelar_viaje
from app.models.viaje import Viaje
from app.models.token import Token
from app.models.ticket import Ticket, EstadoTicket
from app.models.abono import AbonoPlan, AbonoMovimiento
from app.models.asientos_bloqueados import AsientoBloqueado
from app.models.inventario import InventarioEvento
from app.services.ticket_service import reservar_asientos, escanear_ticket
from app.services.abono_service import vincular_lote
from app.services.capacidad_service import snapshot
from app.services.stats_service import obtener_stats_dashboard
from app.core.errors import PrivateAccessFilter


def test_cancel_whole_trip_preserves_all_history_and_blocks_every_entry(db,client):
    vid=trip(db,5); t=token(db,vid,2); code=t.codigo; pid=plan(db,vid,2).id
    pay(db,pid,20)
    issued=reservar_asientos(db,code,selection(1)).tickets[0]
    db.add(AsientoBloqueado(viaje_id=vid,numero_asiento="3",session_id="fake",expira_en=datetime.now(timezone.utc)+timedelta(minutes=5)));db.commit()
    assert client.request("DELETE",f"/api/viajes/{vid}",json={"motivo":"Cancelación del viaje confirmada"}).status_code==200
    db.expire_all()
    assert db.get(Viaje,vid).estado=="cancelado"
    assert db.query(Ticket).count()==1 and db.query(Token).count()==1
    assert db.query(AbonoPlan).count()==1 and db.query(AbonoMovimiento).count()==1
    assert db.query(AsientoBloqueado).count()==0
    assert not escanear_ticket(db,issued.qr_hash)["valido"]
    assert db.get(Ticket,issued.ticket_id).estado==EstadoTicket.VALIDO
    rejects(lambda: reservar_asientos(db,code,selection(2)))
    rejects(lambda: pay(db,pid,80))
    rejects(lambda: token(db,vid,1))
    rejects(lambda: plan(db,vid,1))
    assert client.get(f"/api/viajes/publico/{vid}").status_code==409
    assert client.post(f"/api/viajes/{vid}/descargar-pdf",json={"hashes":[issued.qr_hash]}).status_code==409
    stats=obtener_stats_dashboard(db)
    assert stats["viajes_activos"]==0 and stats["capacidad_total"]==0
    assert stats["saldo_pendiente_abonos"]==0 and stats["ingresos_mes_actual"]==0
    assert stats["abonos_mes_viajes_cancelados"]==20


def test_empty_trip_is_also_soft_cancelled(db,client):
    vid=trip(db,7)
    assert client.request("DELETE",f"/api/viajes/{vid}",json={"motivo":"Cancelación del viaje confirmada"}).status_code==200
    db.expire_all(); assert db.get(Viaje,vid)
    assert client.request("DELETE",f"/api/viajes/{vid}",json={"motivo":"Cancelación del viaje confirmada"}).status_code==200


@pytest.mark.parametrize('action',['emit','pay','sale','scan'])
def test_trip_cancellation_serializes_against_operations(db,action):
    vid=trip(db,4); code=token(db,vid,1).codigo; pid=plan(db,vid,1).id
    first=reservar_asientos(db,code,selection(1)).tickets[0]
    if action=='emit': code=token(db,vid,1).codigo
    operations={
      'emit':lambda s: reservar_asientos(s,code,selection(2)),
      'pay':lambda s: pay(s,pid,100),
      'sale':lambda s: token(s,vid,1),
      'scan':lambda s: escanear_ticket(s,first.qr_hash),
    }
    outcomes=race(lambda s: cancelar_viaje(s,vid,"Cancelación del viaje confirmada"),operations[action])
    assert outcomes[0][0]==200
    assert outcomes[1][0] in (200,409)
    db.expire_all(); assert db.get(Viaje,vid).estado=='cancelado'
    assert not escanear_ticket(db,first.qr_hash)['valido']


def test_existing_unpaid_plan_link_cannot_emit_without_explicit_exception(db,client):
    vid=trip(db,4); pid=plan(db,vid).id; t=token(db,vid,2);tid=t.id;code=t.codigo
    body={'token_id':tid,'motivo':'Administrador comprobó misma compra'}
    assert client.put(f'/api/abonos/{pid}/lote',json=body).status_code==422
    body['titularidad_confirmada']=True
    assert client.put(f'/api/abonos/{pid}/lote',json=body).status_code==200
    assert snapshot(db,vid).comprometidos==2
    db.commit()
    rejects(lambda: reservar_asientos(db,code,selection(1)))
    body['autorizar_emision_anticipada']=True
    assert client.put(f'/api/abonos/{pid}/lote',json=body).status_code==200
    reservar_asientos(db,code,selection(1))
    assert db.query(AbonoMovimiento).count()==0
    assert any(e.datos.get('emision_anticipada') for e in db.query(InventarioEvento))


def test_pdf_requires_possession_of_exact_current_qr_not_seat_numbers(db,client,monkeypatch):
    import app.routes.viajes as route
    from pathlib import Path
    monkeypatch.chdir(Path(__file__).parents[1])
    vid=trip(db,2); code=token(db,vid,2).codigo
    tickets=reservar_asientos(db,code,selection(1,2)).tickets
    html=[]
    def pdf(source,dest):html.append(source.read());dest.write(b'%PDF-test');return SimpleNamespace(err=False)
    monkeypatch.setattr(route.pisa,'CreatePDF',pdf)
    app.dependency_overrides.pop(get_current_user)
    assert client.get(f'/api/viajes/{vid}/descargar-pdf?asientos=1').status_code==401
    url=f'/api/viajes/{vid}/descargar-pdf'
    assert client.post(url,json={'hashes':['no-existe']}).status_code==404
    assert client.post(url,json={'hashes':[tickets[0].qr_hash,'no-existe']}).status_code==404
    assert client.post(url,json={'hashes':[tickets[0].qr_hash]}).status_code==200
    assert len(html)==1


@pytest.mark.parametrize('path,method', [('/api/usuarios/','GET'),('/api/usuarios/','POST'),('/api/roles/','GET'),('/api/tokens/','POST'),('/api/abonos/','POST'),('/api/viajes/','GET')])
def test_operator_cannot_administer_accounts_or_inventory(db,client,path,method):
    app.dependency_overrides[get_current_user]=lambda:{'id':None,'rol':'operador'}
    response=client.request(method,path,json={})
    assert response.status_code==403
    assert db.query(Token).count()==0 and db.query(AbonoPlan).count()==0


def test_access_logs_redact_codes_and_queries():
    record=logging.LogRecord('uvicorn.access',20,'',0,'%s %s %s %s %s',('client','GET','/api/reservar/SECRETO-SIMULADO?hash=privado','1.1',200),None)
    PrivateAccessFilter().filter(record)
    assert 'SECRETO' not in record.getMessage() and 'privado' not in record.getMessage()


def test_discount_and_reissue_do_not_invent_income(db):
    vid=trip(db,2); pid=plan(db,vid,2,total=75).id
    _,t=pay(db,pid,75)
    reservar_asientos(db,t.codigo,selection(1))
    assert obtener_stats_dashboard(db)['ingresos_mes_actual']==75
    assert db.get(AbonoPlan,pid).precio_total==75
    assert db.get(Viaje,vid).precio==100


def test_actor_in_audit_and_cancelled_qr_states_6_7_8_44_45(db,client):
    from app.models.rol import Rol
    from app.models.usuarios import Usuario
    role=Rol(nombre='admin');db.add(role);db.flush()
    user=Usuario(username='admin-simulado',password_hash='solo-prueba',rol_id=role.id);db.add(user);db.commit();uid=user.id
    vid=trip(db,65);code=token(db,vid,5).codigo
    db.info['actor_id']=uid
    one=reservar_asientos(db,code,selection(6,7,8,44,45))
    from app.services.ticket_service import cancelar_ticket
    for t in one.tickets:cancelar_ticket(db,t.ticket_id)
    two=reservar_asientos(db,code,selection(6,7,8,44,45))
    assert {t.qr_hash for t in one.tickets}.isdisjoint(t.qr_hash for t in two.tickets)
    for t in one.tickets: assert not escanear_ticket(db,t.qr_hash)['valido']
    assert db.query(Ticket).count()==10
    assert db.query(InventarioEvento).filter_by(accion='emitir',actor_id=uid).count()==2


def test_references_mandatory_for_new_payment_and_emission(db,client):
    vid=trip(db,3);pid=plan(db,vid,1).id;code=token(db,vid,1).codigo
    assert client.post(f'/api/abonos/{pid}/pagos',json={'monto':100}).status_code==422
    assert client.post(f'/api/reservar/{code}',json={'asientos':[{'numero_asiento':'1','nombre_pasajero':'Simulado'}]}).status_code==422
    assert db.query(AbonoMovimiento).count()==0 and db.query(Ticket).count()==0


def test_email_replay_claimed_once_without_provider_calls(db,client,monkeypatch):
    import app.routes.viajes as route
    vid=trip(db,1);code=token(db,vid,1).codigo;sent=[]
    monkeypatch.setattr(route,'enviar_tiquetes_async',lambda *args: sent.append(True))
    sid='sesion-simulada'
    client.post(f'/api/viajes/{vid}/bloquear-asiento',json={'numero_asiento':'1','session_id':sid})
    data=selection(1,session=sid).model_dump();data['asientos'][0]['email_pasajero']='prueba@example.com';data['token']=code
    for _ in range(2):assert client.post(f'/api/viajes/{vid}/reservar',json=data).status_code==200
    assert sent==[True] and db.query(Ticket).count()==1


@pytest.mark.parametrize('quantity',[1,2,3])
def test_same_purchase_link_quantities_without_another_token(db,quantity):
    vid=trip(db,quantity*2); pid=plan(db,vid,quantity).id;t=token(db,vid,quantity);tid=t.id
    vincular_lote(db,pid,tid,'Confirmación documental de la misma compra',titularidad_confirmada=True)
    assert snapshot(db,vid).comprometidos==quantity
    _,t=pay(db,pid,100)
    assert t.id==tid and db.query(Token).count()==1
    reservar_asientos(db,t.codigo,selection(*range(1,quantity+1)))
    assert snapshot(db,vid).comprometidos==quantity


def test_split_purchase_requires_explicit_future_design_not_guessing(db):
    vid=trip(db,4);pid=plan(db,vid,2).id;tid=token(db,vid,1).id
    rejects(lambda:vincular_lote(db,pid,tid,'Compra parcial sin relación representable',titularidad_confirmada=True))
    assert db.get(AbonoPlan,pid).token_id is None
    assert snapshot(db,vid).comprometidos==3


def test_quantity_change_requires_documented_reason(db):
    from app.schemas.token import TokenUpdate
    from app.services.token_service import actualizar_token
    vid=trip(db,3);tid=token(db,vid,2).id
    rejects(lambda:actualizar_token(db,tid,TokenUpdate(capacidad_total=1)),422)
    assert db.get(Token,tid).capacidad_total==2


def test_admin_map_query_count_bounded_for_65_seats(db,client):
    from sqlalchemy import event
    from conftest import engine
    vid=trip(db,65);code=token(db,vid,65).codigo
    reservar_asientos(db,code,selection(*range(1,66)))
    count=[]
    def query(*args):count.append(True)
    event.listen(engine,'before_cursor_execute',query)
    try: assert client.get(f'/api/viajes/{vid}/asientos-admin').status_code==200
    finally:event.remove(engine,'before_cursor_execute',query)
    assert len(count)<=16


def test_cancel_historical_closed_trip_removes_stale_holds_once(db,client):
    vid=trip(db,1);v=db.get(Viaje,vid);v.estado='cancelado'
    db.add(AsientoBloqueado(viaje_id=vid,numero_asiento='1',session_id='historico',expira_en=datetime.now(timezone.utc)+timedelta(minutes=1)));db.commit()
    for _ in range(2):assert client.request('DELETE',f'/api/viajes/{vid}',json={'motivo':'Confirmación y limpieza de bloqueo histórico'}).status_code==200
    assert db.query(AsientoBloqueado).count()==0
    assert db.query(InventarioEvento).filter_by(accion='cancelar_viaje').count()==1


def test_change_empty_bus_clears_temporary_selection_not_commercial_rights(db,client):
    from app.models.bus import Bus
    vid=trip(db,65)
    bus=Bus(nombre='Bus pequeño simulado',capacidad_total=5);db.add(bus);db.flush();bid=bus.id
    db.add(AsientoBloqueado(viaje_id=vid,numero_asiento='65',session_id='seleccion-anterior',expira_en=datetime.now(timezone.utc)+timedelta(minutes=1)));db.commit()
    assert client.put(f'/api/viajes/{vid}',json={'bus_id':bid}).status_code==200
    assert db.query(AsientoBloqueado).count()==0
    assert snapshot(db,vid).capacidad==5
    db.commit()
    token(db,vid,1)
    assert client.put(f'/api/viajes/{vid}',json={'bus_id':1}).status_code==409

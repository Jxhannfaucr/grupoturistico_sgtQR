"""Modelo 2x57: escrituras exclusivamente sobre PostgreSQL efímero de conftest."""
from datetime import datetime, timedelta
import pytest
from pydantic import ValidationError
from test_migration_api import client
from test_capacity import token, plan, pay, selection, rejects
from app.schemas.buses import BusCreate
from app.models.asiento import Asiento
from app.models.ticket import Ticket
from app.services.capacidad_service import snapshot
from app.services.ticket_service import reservar_asientos, cancelar_ticket


def new_trip(client):
    bus=client.post('/api/buses/',json={'nombre':'2x57','capacidad_total':57,'tipo_plantilla':'2x57'})
    assert bus.status_code==201 and bus.json()['tipo_plantilla']=='2x57'
    result=client.post('/api/viajes/',json={'nombre':'Ensayo 2x57','fecha_salida':(datetime.now()+timedelta(days=60)).date().isoformat(),
        'hora_salida':'03:30','precio':100,'lugar_abordaje':'Punto simulado','bus_id':bus.json()['id']})
    assert result.status_code==201
    return bus.json()['id'],result.json()['viaje']['id']


@pytest.mark.parametrize('capacity',[1,52,56,58,65])
def test_2x57_requires_exact_capacity(capacity):
    with pytest.raises(ValidationError):BusCreate(nombre='2x57',capacidad_total=capacity,tipo_plantilla='2x57')


def test_2x57_create_list_trip_and_capacity_guard(db,client):
    bid,vid=new_trip(client)
    assert client.get('/api/buses/').json()[0]['tipo_plantilla']=='2x57'
    assert {s.numero for s in db.query(Asiento).filter_by(viaje_id=vid)}=={str(n) for n in range(1,58)}
    for path in [f'/api/viajes/{vid}/asientos-admin',f'/api/viajes/publico/{vid}']:
        r=client.get(path);assert r.status_code==200 and r.json()['tipo_plantilla']=='2x57' and r.json()['total_asientos']==57
    assert client.put(f'/api/buses/{bid}',json={'capacidad_total':56}).status_code==422
    assert client.get(f'/api/buses/{bid}').json()['capacidad_total']==57


def test_2x57_full_capacity_reissue_and_pdf_keep_real_numbers(db,client,monkeypatch):
    from pathlib import Path
    from io import BytesIO
    from pypdf import PdfReader
    bid,vid=new_trip(client);code=token(db,vid,57).codigo
    issued=reservar_asientos(db,code,selection(*range(1,58)))
    assert len(issued.tickets)==57 and snapshot(db,vid).disponibles==0
    rejects(lambda:token(db,vid,1))
    old=next(t for t in issued.tickets if t.numero_asiento=='57')
    cancelar_ticket(db,old.ticket_id)
    assert snapshot(db,vid).comprometidos==57 and snapshot(db,vid).fisicamente_libres==1
    again=reservar_asientos(db,code,selection(57)).tickets[0]
    assert again.qr_hash!=old.qr_hash and db.query(Ticket).count()==58
    assert db.get(Ticket,old.ticket_id).estado=='cancelado'
    assert snapshot(db,vid).vendidos==57
    monkeypatch.chdir(Path(__file__).resolve().parents[1])
    pdf=client.post(f'/api/viajes/{vid}/descargar-pdf',json={'hashes':[again.qr_hash]})
    assert pdf.status_code==200 and pdf.content.startswith(b'%PDF')
    assert '57' in ''.join(page.extract_text() for page in PdfReader(BytesIO(pdf.content)).pages)
    exported=client.get(f'/api/viajes/{vid}/exportar-pasajeros')
    assert exported.status_code==200 and exported.content.startswith(b'%PDF')


def test_2x57_abono_transition_respects_existing_commitment(db,client):
    _,vid=new_trip(client);pid=plan(db,vid,56).id;token(db,vid,1)
    assert snapshot(db,vid).comprometidos==57
    rejects(lambda:token(db,vid,1))
    _,lot=pay(db,pid,100)
    assert lot.capacidad_total==56 and snapshot(db,vid).comprometidos==57
    reservar_asientos(db,lot.codigo,selection(53,54,55,56,57))
    assert snapshot(db,vid).comprometidos==57 and snapshot(db,vid).vendidos==5

from pathlib import Path
from types import SimpleNamespace
import pytest
from fastapi import FastAPI, HTTPException
from fastapi.testclient import TestClient
from sqlalchemy import text
from sqlalchemy.exc import IntegrityError, SQLAlchemyError
from conftest import Session, engine
from test_capacity import trip, token, plan, selection, pay, rejects
from app.models.ticket import Ticket
from app.models.token import Token
from app.models.abono import AbonoPlan
from app.models.asiento import Asiento
from app.models.inventario import InventarioEvento
from app.services.ticket_service import reservar_asientos, cancelar_ticket, unavailable_numbers
from app.services.capacidad_service import snapshot
from app.core.errors import install_error_handlers

MIGRATION=Path(__file__).parents[1]/"migrations/001_unified_capacity.sql"


def legacy_schema():
    # Recrear restricciones/columnas anteriores sobre datos sintéticos únicamente.
    with engine.begin() as c:
        for sql in [
            "DROP TABLE abono_correcciones", "ALTER TABLE viajes DROP COLUMN fecha_finalizacion", "DROP TABLE emision_operaciones", "DROP TABLE inventario_eventos",
            "DROP INDEX tickets_asiento_vigente_key",
            "ALTER TABLE tickets ADD CONSTRAINT tickets_asiento_id_key UNIQUE(asiento_id)",
            "ALTER TABLE tickets ALTER COLUMN estado DROP NOT NULL",
            "ALTER TABLE tokens DROP COLUMN cancelado_en, DROP COLUMN cancelacion_motivo",
            "ALTER TABLE abono_planes DROP COLUMN cancelado_en, DROP COLUMN cancelacion_motivo, DROP COLUMN emision_anticipada_autorizada",
            "ALTER TABLE abono_movimientos DROP COLUMN operacion_id",
            "ALTER TABLE tokens DROP CONSTRAINT tokens_capacidad_positiva, DROP CONSTRAINT tokens_uso_valido",
        ]: c.execute(text(sql))


def migrate():
    raw=engine.raw_connection()
    try:
        with raw.cursor() as cursor: cursor.execute(MIGRATION.read_text())
        raw.commit()
    except Exception:
        raw.rollback(); raise
    finally: raw.close()


def test_migration_preserves_history_supports_reissue_and_reruns(db):
    vid=trip(db,2); code=token(db,vid,2).codigo
    issued=reservar_asientos(db,code,selection(1)).tickets[0]
    cancelar_ticket(db,issued.ticket_id)
    db.close(); legacy_schema(); migrate(); migrate()
    result=reservar_asientos(db,code,selection(1))
    assert result.tickets[0].qr_hash!=issued.qr_hash
    assert db.query(Ticket).count()==2
    assert db.get(Ticket,issued.ticket_id).qr_hash==issued.qr_hash
    with engine.connect() as c:
        assert c.execute(text("SELECT count(*) FROM pg_constraint WHERE conname='tickets_asiento_id_key'")).scalar()==0
        assert c.execute(text("SELECT count(*) FROM pg_indexes WHERE indexname='tickets_asiento_vigente_key'")).scalar()==1


def test_migration_invalid_counter_aborts_without_partial_schema(db):
    vid=trip(db,2); token(db,vid,1); db.close(); legacy_schema()
    with engine.begin() as c: c.execute(text("UPDATE tokens SET capacidad_usada=3"))
    with pytest.raises(Exception,match="Contadores históricos incompatibles"): migrate()
    with engine.connect() as c:
        assert c.execute(text("SELECT count(*) FROM information_schema.columns WHERE table_name='tokens' AND column_name='cancelado_en'")).scalar()==0
        assert c.execute(text("SELECT count(*) FROM pg_constraint WHERE conname='tickets_asiento_id_key'")).scalar()==1
        assert c.execute(text("SELECT capacidad_usada FROM tokens")).scalar()==3


def test_migration_duplicate_plan_link_requires_confirmation(db):
    vid=trip(db,6); a=plan(db,vid).id; b=plan(db,vid).id; tid=token(db,vid,2).id
    db.close(); legacy_schema()
    with engine.begin() as c:
        c.execute(text("ALTER TABLE abono_planes DROP CONSTRAINT abono_planes_token_id_key"))
        c.execute(text("UPDATE abono_planes SET token_id=:t"),{"t":tid})
    with pytest.raises(Exception,match="planes que comparten token"): migrate()
    with engine.connect() as c:
        assert c.execute(text("SELECT count(*) FROM abono_planes WHERE token_id=:t"),{"t":tid}).scalar()==2


def test_migration_issues_schema_preserves_payments_and_new_adjustment(db):
    from app.models.abono import AbonoMovimiento, AbonoCorreccion
    from app.schemas.abono import AbonoCorreccionCreate
    from app.services.abono_service import corregir_pago
    from app.services.pagos_service import total_abonado
    vid=trip(db,2);pid=plan(db,vid,1).id;_,t=pay(db,pid,100);tid=t.id
    mid=db.query(AbonoMovimiento).one().id
    db.close();legacy_schema();migrate()
    p=corregir_pago(db,pid,mid,AbonoCorreccionCreate(monto_anterior=100,monto_nuevo=50,
        motivo='Error de digitación documentado',confirmado=True,operacion_id='migracion-correccion-0001'))
    assert p.estado=='activo' and p.token_id==tid and total_abonado(db,pid)==50
    assert db.query(AbonoMovimiento).one().monto==100
    db.close();migrate()
    assert db.query(AbonoCorreccion).count()==1 and total_abonado(db,pid)==50
    with engine.connect() as c:
        assert c.execute(text("SELECT data_type FROM information_schema.columns WHERE table_name='viajes' AND column_name='fecha_finalizacion'")).scalar()=='timestamp with time zone'
        assert c.execute(text("SELECT fecha_finalizacion FROM viajes WHERE id=:v"),{'v':vid}).scalar() is None


def test_migration_rejects_ambiguous_real_end_and_rolls_back(db):
    vid=trip(db,2);db.close();legacy_schema()
    with engine.begin() as c:c.execute(text('ALTER TABLE viajes ADD COLUMN fecha_finalizacion timestamp without time zone'))
    with pytest.raises(Exception,match='confirmar zona horaria'):migrate()
    with engine.connect() as c:
        assert c.execute(text("SELECT count(*) FROM pg_constraint WHERE conname='tickets_asiento_id_key'")).scalar()==1
        assert c.execute(text("SELECT to_regclass('abono_correcciones')")).scalar() is None
        assert c.execute(text('SELECT count(*) FROM viajes WHERE id=:v'),{'v':vid}).scalar()==1


@pytest.fixture
def client():
    from app.main import app
    from app.database import get_db
    from app.routes.auth import get_current_user
    def isolated_db():
        with Session() as s:
            try: yield s
            except Exception: s.rollback(); raise
    app.dependency_overrides[get_db]=isolated_db
    app.dependency_overrides[get_current_user]=lambda: {"id":None,"rol":"admin"}
    with TestClient(app,raise_server_exceptions=False) as c: yield c
    app.dependency_overrides.clear()


def test_both_http_checkout_paths_history_and_public_map(db,client):
    vid=trip(db,3); code=token(db,vid,3).codigo
    direct=client.post(f"/api/reservar/{code}",json=selection(1).model_dump())
    assert direct.status_code==201
    first=direct.json()["tickets"][0]
    sid="sesion-simulada-1"
    assert client.post(f"/api/viajes/{vid}/bloquear-asiento",json={"numero_asiento":"2","session_id":sid}).status_code==200
    payload={**selection(2,session=sid,op="http-emision-unica-0001").model_dump(),"token":code}
    one=client.post(f"/api/viajes/{vid}/reservar",json=payload)
    repeat=client.post(f"/api/viajes/{vid}/reservar",json=payload)
    assert one.status_code==repeat.status_code==200 and one.json()==repeat.json()
    cancelled=client.patch(f"/api/tickets/{first['ticket_id']}/cancelar")
    assert cancelled.status_code==200
    public=client.get(f"/api/viajes/publico/{vid}").json()
    assert "1" not in public["asientos_ocupados"] and "2" in public["asientos_ocupados"]
    assert "pasajero" not in str(public) and "qr_hash" not in str(public)
    assert client.post(f"/api/reservar/{code}",json=selection(1).model_dump()).status_code==201
    db.expire_all(); assert db.query(Ticket).count()==3
    cap=client.get(f"/api/viajes/{vid}/capacidad").json()
    assert (cap["vendidos"],cap["comprometidos"],cap["disponibles"])==(2,3,0)
    stats=client.get("/api/stats/dashboard").json()
    assert stats["asientos_vendidos"]==2 and stats["asientos_abonados"]==1


def test_admin_cancel_body_required_and_no_hard_delete(db,client):
    vid=trip(db,3); pid=plan(db,vid).id; tid=token(db,vid,1).id
    assert client.patch(f"/api/abonos/{pid}/cancelar").status_code==422
    assert client.request("DELETE",f"/api/tokens/{tid}").status_code==422
    reason={"motivo":"Cancelación simulada por administrador"}
    assert client.patch(f"/api/abonos/{pid}/cancelar",json=reason).status_code==200
    assert client.request("DELETE",f"/api/tokens/{tid}",json=reason).status_code==204
    db.expire_all(); assert db.get(Token,tid) and db.get(AbonoPlan,pid)
    assert client.get("/api/tokens/").json()==[]
    history=client.get("/api/tokens/?incluir_cancelados=true").json()
    assert len(history)==1 and history[0]["estado"]=="cancelado"


def test_admin_map_cannot_show_green_if_live_ticket_exists(db,client):
    vid=trip(db,1); issued=reservar_asientos(db,token(db,vid,1).codigo,selection(1))
    seat=db.query(Asiento).one(); seat.estado="disponible"; db.commit()
    mapa=client.get(f"/api/viajes/{vid}/asientos-admin").json()["mapa"]
    assert mapa[0]["pasajero"] is not None
    assert "1" in unavailable_numbers(db,vid)
    assert client.get("/api/viajes/").json()[0]["asientos_vendidos_count"]==1


def test_errors_never_expose_sql_parameters_or_validation_inputs():
    app=FastAPI(); install_error_handlers(app)
    sensitive="SQL-secreto-simulado-no-real"
    @app.get("/integrity")
    def integrity():
        orig=Exception(sensitive)
        orig.diag=SimpleNamespace(constraint_name="tickets_asiento_vigente_key")
        raise IntegrityError("INSERT SQL interno",{"secret":sensitive},orig)
    @app.get("/database")
    def database(): raise SQLAlchemyError(sensitive)
    @app.get("/legacy")
    def legacy(): raise HTTPException(500,sensitive)
    @app.get("/unexpected")
    def unexpected(): raise RuntimeError(sensitive)
    @app.get("/validate/{number}")
    def validate(number:int): return number
    with TestClient(app,raise_server_exceptions=False) as c:
        for path,status in [("/integrity",409),("/database",500),("/legacy",500),("/unexpected",500),(f"/validate/{sensitive}",422)]:
            r=c.get(path); assert r.status_code==status
            assert sensitive not in r.text and "INSERT" not in r.text and "asiento_id" not in r.text


def test_historical_overcommit_conserved_blocks_growth_not_transition(db):
    vid=trip(db,2); p=plan(db,vid); pid=p.id
    # Simular un lote legado distinto, sin inferir duplicidad por nombre.
    legacy=Token(viaje_id=vid,codigo="SIMULADO-LEGACY",capacidad_total=2,capacidad_usada=0,cliente=p.cliente_nombre)
    db.add(legacy); db.commit()
    assert snapshot(db,vid).comprometidos==4
    rejects(lambda: token(db,vid,1))
    pay(db,pid,100)  # Cambiar de etapa no agrega capacidad.
    assert snapshot(db,vid).comprometidos==4 and db.query(Token).count()==2


def test_unverified_seat_not_silently_freed_or_double_counted(db):
    vid=trip(db,3); t=token(db,vid,2); tid=t.id
    seat=db.query(Asiento).filter_by(viaje_id=vid,numero="1").one()
    seat.estado="reservado"; seat.token_id=tid; db.commit()
    state=snapshot(db,vid)
    assert state.comprometidos==2 and state.incidencias
    seat=db.query(Asiento).filter_by(viaje_id=vid,numero="2").one()
    seat.estado="reservado"; db.commit()
    assert snapshot(db,vid).comprometidos==3
    rejects(lambda: token(db,vid,1))


def test_preflight_is_valid_before_and_after_migration(db):
    vid=trip(db,2); token(db,vid,1)
    script=(MIGRATION.parent/"000_preflight_readonly.sql").read_text()
    for before in (True,False):
        db.close()
        if before: legacy_schema()
        else: migrate()
        raw=engine.raw_connection()
        try:
            with raw.cursor() as c: c.execute(script)
            raw.commit()
        finally: raw.close()


def test_operational_pdf_and_manifest_exclude_cancelled_history(db,client,monkeypatch):
    import app.routes.viajes as route
    monkeypatch.chdir(Path(__file__).parents[1])
    vid=trip(db,1); code=token(db,vid,1).codigo
    old=selection(1); old.asientos[0].nombre_pasajero="HISTORICO_SIMULADO"
    issued=reservar_asientos(db,code,old).tickets[0]
    cancelar_ticket(db,issued.ticket_id)
    new=selection(1); new.asientos[0].nombre_pasajero="VIGENTE_SIMULADO"
    reservar_asientos(db,code,new)
    html=[]
    def pdf(source,dest):
        html.append(source.read()); dest.write(b"%PDF-prueba"); return SimpleNamespace(err=False)
    monkeypatch.setattr(route.pisa,"CreatePDF",pdf)
    for url in (f"/api/viajes/{vid}/descargar-pdf?asientos=1",f"/api/viajes/{vid}/exportar-pasajeros"):
        result=client.get(url)
        assert result.status_code==200
        assert "VIGENTE_SIMULADO" in html[-1] and "HISTORICO_SIMULADO" not in html[-1]
    assert db.query(Ticket).count()==2


@pytest.mark.parametrize("definition", [
    "CREATE INDEX tickets_asiento_vigente_key ON tickets(asiento_id) WHERE estado IS DISTINCT FROM 'cancelado'",
    "CREATE UNIQUE INDEX tickets_asiento_vigente_key ON tickets(asiento_id)",
    "CREATE UNIQUE INDEX tickets_asiento_vigente_key ON tickets(asiento_id) WHERE estado='valido'",
    "CREATE UNIQUE INDEX tickets_asiento_vigente_key ON tickets(token_id) WHERE estado IS DISTINCT FROM 'cancelado'",
    "CREATE UNIQUE INDEX tickets_asiento_vigente_key ON tickets(asiento_id,token_id) WHERE estado IS DISTINCT FROM 'cancelado'",
])
def test_migration_rejects_wrong_partial_index_before_dropping_old(db,definition):
    trip(db); db.close(); legacy_schema()
    with engine.begin() as c: c.execute(text(definition))
    with pytest.raises(Exception,match="índice parcial incompatible"): migrate()
    with engine.connect() as c:
        assert c.execute(text("SELECT count(*) FROM pg_constraint WHERE conname='tickets_asiento_id_key' AND conrelid='tickets'::regclass")).scalar()==1
        assert c.execute(text("SELECT count(*) FROM information_schema.columns WHERE table_name='tokens' AND column_name='cancelado_en'")).scalar()==0


def test_65_seats_70_legacy_commitments_can_issue_and_complete_plan(db):
    vid=trip(db,65); pid=plan(db,vid,2).id
    # Compromisos históricos distintos, insertados exclusivamente en la base efímera.
    a=Token(viaje_id=vid,codigo="SIMULADO-LEGACY-A",capacidad_total=64,capacidad_usada=0)
    b=Token(viaje_id=vid,codigo="SIMULADO-LEGACY-B",capacidad_total=4,capacidad_usada=0)
    db.add_all([a,b]); db.commit()
    assert snapshot(db,vid).comprometidos==70
    rejects(lambda: token(db,vid,1))
    rejects(lambda: plan(db,vid,1))
    reservar_asientos(db,"SIMULADO-LEGACY-A",selection(1,2))
    p,t=pay(db,pid,100); code=t.codigo
    assert snapshot(db,vid).comprometidos==70
    reservar_asientos(db,code,selection(3,4))
    reservar_asientos(db,"SIMULADO-LEGACY-B",selection(5))
    assert snapshot(db,vid).vendidos==5
    assert snapshot(db,vid).comprometidos==70
    reservar_asientos(db,"SIMULADO-LEGACY-A",selection(*range(6,66)))
    assert snapshot(db,vid).vendidos==65
    rejects(lambda: reservar_asientos(db,"SIMULADO-LEGACY-B",selection(65)))
    assert snapshot(db,vid).comprometidos==70


def test_legacy_delete_cascades_replaced_and_payments_preserved(db):
    from sqlalchemy.exc import IntegrityError
    vid=trip(db,3);pid=plan(db,vid,1).id;pay(db,pid,40);tid=token(db,vid,1).id
    db.close();legacy_schema()
    with engine.begin() as c:
        for table,column,parent in [('abono_movimientos','plan_id','abono_planes'),('tokens','viaje_id','viajes'),('asientos','viaje_id','viajes')]:
            name=f'{table}_{column}_fkey'
            c.execute(text(f'ALTER TABLE {table} DROP CONSTRAINT {name}'))
            c.execute(text(f'ALTER TABLE {table} ADD CONSTRAINT {name} FOREIGN KEY ({column}) REFERENCES {parent}(id) ON DELETE CASCADE'))
    migrate()
    with engine.connect() as c:
        assert c.execute(text("SELECT count(*) FROM pg_constraint WHERE conname IN ('abono_movimientos_plan_id_fkey','tokens_viaje_id_fkey','asientos_viaje_id_fkey') AND confdeltype='r'")).scalar()==3
    with pytest.raises(IntegrityError):
        db.execute(text('DELETE FROM abono_planes WHERE id=:id'),{'id':pid});db.commit()
    db.rollback()
    # El ORM tampoco elimina movimientos antes de intentar borrar el padre.
    p=db.get(AbonoPlan,pid);assert p.movimientos
    db.delete(p)
    with pytest.raises(IntegrityError):db.commit()
    db.rollback()
    from app.models.abono import AbonoMovimiento
    assert db.query(AbonoMovimiento).count()==1 and db.get(AbonoPlan,pid)
    with pytest.raises(IntegrityError):
        db.execute(text('DELETE FROM viajes WHERE id=:id'),{'id':vid});db.commit()
    db.rollback()
    assert db.get(Token,tid)

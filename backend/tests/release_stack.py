"""Ensayo real de publicación. No importa conftest ni carga backend/.env.
Ejecutar desde raíz con Python del entorno de pruebas y frontend ya compilado
con NEXT_PUBLIC_API_URL=http://127.0.0.1:5009. No acepta URLs externas.
"""
import os,sys,json,time,secrets,tempfile,subprocess,hashlib,signal
if __name__ != "__main__": raise RuntimeError("Ejecutar explícitamente el ensayo local; no importar desde la aplicación")
from pathlib import Path
from datetime import datetime,timedelta
from urllib.parse import urlsplit,urlunsplit
import pgserver,httpx,psycopg2
ROOT=Path(__file__).resolve().parents[2]
RUN=Path(tempfile.mkdtemp(prefix='sgtqr-release-',dir='/private/tmp'));RUN.chmod(0o700)
os.environ['PYTHON_DOTENV_DISABLED']='1'
for k in ['DB_HOST','DB_USER','DB_PASSWORD','DB_NAME','DB_PORT','RESEND_API_KEY','EMAIL_FROM']:
 os.environ[k]=''
os.environ['SECRET_KEY']=secrets.token_urlsafe(48)
server=pgserver.get_server(RUN/'postgres',cleanup_mode='delete')
uri=server.get_uri();assert str(RUN) in uri
os.environ['DATABASE_URL']=uri
sys.path.insert(0,str(ROOT/'backend'))
from app.database import Base,engine,SessionLocal
from app.models.rol import Rol
from app.models.usuarios import Usuario
from app.core.security import get_password_hash
Base.metadata.create_all(engine)
# Esquema legado sintético: la migración es ejercitada bajo la barrera antes de la API.
with engine.begin() as c:
 from sqlalchemy import text
 for sql in ['DROP TABLE abono_correcciones','ALTER TABLE viajes DROP COLUMN fecha_finalizacion','DROP TABLE emision_operaciones','DROP TABLE inventario_eventos',
  'DROP INDEX tickets_asiento_vigente_key','ALTER TABLE tickets ADD CONSTRAINT tickets_asiento_id_key UNIQUE(asiento_id)',
  'ALTER TABLE tokens DROP COLUMN cancelado_en,DROP COLUMN cancelacion_motivo',
  'ALTER TABLE abono_planes DROP COLUMN cancelado_en,DROP COLUMN cancelacion_motivo,DROP COLUMN emision_anticipada_autorizada',
  'ALTER TABLE abono_movimientos DROP COLUMN operacion_id']:
  c.execute(text(sql))

def script(path,target=uri):
 assert str(RUN) in target
 c=psycopg2.connect(target)
 try:
  with c.cursor() as q:q.execute((ROOT/path).read_text())
  c.commit()
 except Exception:c.rollback();raise
 finally:c.close()

script('backend/release/check_permissions_readonly.sql')
script('backend/release/pause_writes.sql');script('backend/release/check_write_gate.sql')
script('backend/migrations/000_preflight_readonly.sql')
script('backend/migrations/001_unified_capacity.sql')
script('backend/release/pause_writes.sql');script('backend/release/check_write_gate.sql')
script('backend/release/resume_writes.sql')
password=secrets.token_urlsafe(24)
with SessionLocal() as s:
 for name,user in [('admin','release-admin'),('operador','release-operator')]:
  role=Rol(nombre=name);s.add(role);s.flush()
  s.add(Usuario(username=user,password_hash=get_password_hash(password),rol_id=role.id))
 s.commit()
config=RUN/'fixture.json';config.write_text(json.dumps({'password':password}));config.chmod(0o600)
os.environ['SGTQR_RELEASE_FIXTURE']=str(config)
processes=[]; handles=[]

def start_backend():
 log=(RUN/'backend.log').open('a');handles.append(log)
 p=subprocess.Popen([sys.executable,'-m','uvicorn','app.main:app','--host','127.0.0.1','--port','5009'],cwd=ROOT/'backend',env=os.environ.copy(),stdout=log,stderr=log,start_new_session=True);processes.append(p)
 for _ in range(100):
  if p.poll() is not None:raise RuntimeError('Backend de ensayo no inició; revisar log privado')
  try:
   if httpx.get('http://127.0.0.1:5009/health',timeout=1).status_code==200:return p
  except httpx.HTTPError:pass
  time.sleep(.1)
 raise RuntimeError('Timeout backend aislado')

def stop(p):
 if p.poll() is None:
  os.killpg(p.pid,signal.SIGTERM)
  try:p.wait(timeout=10)
  except subprocess.TimeoutExpired:os.killpg(p.pid,signal.SIGKILL);p.wait()

def fingerprint(target=uri):
 c=psycopg2.connect(target)
 try:
  with c.cursor() as q:
   q.execute("SELECT tablename FROM pg_tables WHERE schemaname='public' ORDER BY tablename")
   rows={}
   for (t,) in q.fetchall():
    from psycopg2 import sql
    q.execute(sql.SQL('SELECT to_jsonb(t)::text FROM public.{} t ORDER BY id').format(sql.Identifier(t)))
    rows[t]=[x[0] for x in q.fetchall()]
   q.execute("SELECT sequencename,last_value FROM pg_sequences WHERE schemaname='public' ORDER BY sequencename")
   rows['sequences']=q.fetchall()
   return hashlib.sha256(json.dumps(rows,sort_keys=True,default=str).encode()).hexdigest()
 finally:c.close()

report={'isolation':'PostgreSQL privado; sin .env; HTTP real; sin mocks de API','checks':[]}
try:
 backend=start_backend()
 log=(RUN/'frontend.log').open('w');handles.append(log)
 front=subprocess.Popen(['npm','run','start','--','--hostname','127.0.0.1','--port','3010'],cwd=ROOT/'frontend',env={**os.environ,'NEXT_TELEMETRY_DISABLED':'1'},stdout=log,stderr=log,start_new_session=True);processes.append(front)
 for _ in range(100):
  try:
   if httpx.get('http://127.0.0.1:3010',timeout=1).status_code==200:break
  except httpx.HTTPError:pass
  time.sleep(.1)
 else:raise RuntimeError('Timeout frontend aislado')
 p=subprocess.run(['npx','playwright','test','--config','playwright.release.config.ts'],cwd=ROOT/'frontend',env=os.environ.copy(),stdout=subprocess.PIPE,stderr=subprocess.STDOUT,text=True)
 (RUN/'browser.log').write_text(p.stdout)
 if p.returncode:raise RuntimeError('Prueba integrada falló; revisar browser.log privado')
 report['checks'].append('Frontend + backend + PostgreSQL: flujos comerciales y seguridad HTTP reales aprobados')
 auth=httpx.post('http://127.0.0.1:5009/api/auth/login',data={'username':'release-admin','password':password}).json()['access_token']
 headers={'Authorization':'Bearer '+auth}
 state=json.loads(config.read_text());vid=state['viaje_id']
 before=fingerprint()
 script('backend/release/pause_writes.sql');script('backend/release/check_write_gate.sql')
 # Todos los tipos DML rechazados incluso como propietario y en sesión réplica.
 for statement in ["INSERT INTO roles(nombre) VALUES ('no-debe-existir')","UPDATE viajes SET nombre='no-cambia' WHERE id=%s"%vid,"DELETE FROM tickets WHERE false","TRUNCATE asientos_bloqueados"]:
  c=psycopg2.connect(uri)
  try:
   with c.cursor() as q:
    q.execute('SET session_replication_role=replica')
    try:q.execute(statement)
    except psycopg2.Error as e:assert e.pgcode=='55000'
    else:raise AssertionError('Barrera permitió DML')
   c.rollback()
  finally:c.close()
 # Request real a API durante mantenimiento y después de reiniciar proceso.
 sale={'viaje_id':vid,'capacidad_total':1,'cliente':'venta que debe rechazarse'}
 assert httpx.post('http://127.0.0.1:5009/api/tokens/',json=sale,headers=headers).status_code==500
 stop(backend);backend=start_backend()
 assert httpx.post('http://127.0.0.1:5009/api/tokens/',json=sale,headers=headers).status_code==500
 assert fingerprint()==before
 report['checks'].append('Pausa duradera ante API directa, INSERT/UPDATE/DELETE/TRUNCATE y reinicio; filas y secuencias sin cambios')
 # pg_dump/restore reales en otro DB privado; barrera incluida en el respaldo.
 pg_bin=Path(pgserver.__file__).parent/'pginstall'/'bin';dump=RUN/'backup.dump'
 subprocess.run([str(pg_bin/'pg_dump'),'--format=custom','--schema=public','--schema=sgtqr_release','--file',str(dump),'--dbname',uri],check=True,capture_output=True)
 c=psycopg2.connect(uri);c.autocommit=True
 with c.cursor() as q:q.execute('CREATE DATABASE release_restore')
 c.close()
 u=urlsplit(uri);restored=urlunsplit((u.scheme,u.netloc,'/release_restore',u.query,u.fragment))
 # La BD nueva incluye public vacío: se retira solo en el destino aislado.
 c=psycopg2.connect(restored)
 with c.cursor() as q:
  q.execute("SELECT count(*) FROM pg_class c JOIN pg_namespace n ON n.oid=c.relnamespace WHERE n.nspname='public'")
  assert q.fetchone()[0]==0
  q.execute('DROP SCHEMA public')
 c.commit();c.close()
 restore=subprocess.run([str(pg_bin/'pg_restore'),'--exit-on-error','--single-transaction','--no-owner','--no-acl','--dbname',restored,str(dump)],capture_output=True,text=True)
 (RUN/'restore.log').write_text(restore.stderr)
 if restore.returncode: raise RuntimeError('Falló restauración aislada; revisar restore.log privado')
 assert fingerprint(restored)==before
 script('backend/release/check_write_gate.sql',restored)
 script('backend/release/resume_writes.sql',restored)
 report['checks'].append('Backup custom y restauración real en segunda BD: filas/secuencias idénticas, barrera preservada y retirada solo en copia')
 # Rotación exclusivamente de la clave aleatoria del ensayo; mismo usuario/BD/QR.
 stop(backend);os.environ['SECRET_KEY']=secrets.token_urlsafe(48);backend=start_backend()
 assert httpx.get('http://127.0.0.1:5009/api/viajes/',headers=headers).status_code==401
 auth2=httpx.post('http://127.0.0.1:5009/api/auth/login',data={'username':'release-admin','password':password}).json()['access_token']
 headers={'Authorization':'Bearer '+auth2}
 assert httpx.get('http://127.0.0.1:5009/api/viajes/',headers=headers).status_code==200
 assert fingerprint()==before
 script('backend/release/check_write_gate.sql')
 report['checks'].append('Rotación JWT aislada: sesión anterior 401, login nuevo 200, mismos datos/QR y pausa aún activa')
 script('backend/release/resume_writes.sql')
 assert httpx.post('http://127.0.0.1:5009/api/tokens/',json=sale,headers=headers).status_code==201
 report['checks'].append('Reapertura explícita: escritura API vuelve a funcionar')
 report['result']='PASS'
except Exception as e:
 report['result']='FAIL';report['error_category']=type(e).__name__
 raise
finally:
 for p in reversed(processes):stop(p)
 for h in handles:h.close()
 engine.dispose()
 (RUN/'report.json').write_text(json.dumps(report,ensure_ascii=False,indent=2))
 print(json.dumps({'result':report.get('result'),'report':str(RUN/'report.json'),'checks':report['checks']},ensure_ascii=False),flush=True)

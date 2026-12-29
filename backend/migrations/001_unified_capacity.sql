-- MANUAL. No se ejecuta al iniciar la aplicación. Pausar escrituras y hacer respaldo antes.
BEGIN;
SET LOCAL lock_timeout = '5s';
SET LOCAL statement_timeout = '60s';
LOCK TABLE viajes, tokens, abono_planes, abono_movimientos, asientos, tickets, asientos_bloqueados IN SHARE ROW EXCLUSIVE MODE;
-- Fallar sin corregir automáticamente datos incompatibles.
DO $$ BEGIN
 IF EXISTS(SELECT 1 FROM tokens WHERE capacidad_total IS NULL OR capacidad_usada IS NULL OR capacidad_usada < 0 OR capacidad_total <= 0 OR capacidad_usada > capacidad_total) THEN
  RAISE EXCEPTION 'Contadores históricos incompatibles; ejecutar conciliación aprobada antes';
 END IF;
 IF EXISTS(SELECT 1 FROM tickets WHERE asiento_id IS NULL OR token_id IS NULL OR estado IS NULL) THEN
  RAISE EXCEPTION 'Tiquetes históricos incompletos; requieren confirmación';
 END IF;
 IF EXISTS(SELECT token_id FROM abono_planes WHERE token_id IS NOT NULL GROUP BY token_id HAVING count(*) > 1) THEN
  RAISE EXCEPTION 'Hay planes que comparten token; no fusionar automáticamente';
 END IF;
 IF EXISTS(SELECT 1 FROM abono_planes WHERE cantidad_asientos_proyectados IS NULL OR cantidad_asientos_proyectados <= 0) THEN
  RAISE EXCEPTION 'Cantidades históricas de abonos incompatibles; requieren confirmación';
 END IF;
 IF EXISTS(SELECT viaje_id,numero FROM asientos GROUP BY viaje_id,numero HAVING count(*) > 1)
 OR EXISTS(SELECT viaje_id,numero_asiento FROM asientos_bloqueados GROUP BY viaje_id,numero_asiento HAVING count(*) > 1) THEN
  RAISE EXCEPTION 'Asientos o bloqueos duplicados; requieren conciliación';
 END IF;
END $$;
-- Impedir pérdida silenciosa del historial por cascadas observadas en producción.
-- Validar primero la nueva FK; después retirar y reemplazar la anterior.
DO $$ DECLARE f record; replacement text; BEGIN
 FOR f IN
  SELECT c.conname,c.conrelid,c.confrelid,a.attname
  FROM pg_constraint c JOIN pg_attribute a ON a.attrelid=c.conrelid AND a.attnum=c.conkey[1]
  WHERE c.contype='f' AND array_length(c.conkey,1)=1 AND c.confdeltype IN ('c','n','d')
   AND ((c.conrelid='abono_movimientos'::regclass AND a.attname='plan_id' AND c.confrelid='abono_planes'::regclass)
    OR (c.conrelid='tokens'::regclass AND a.attname='viaje_id' AND c.confrelid='viajes'::regclass)
    OR (c.conrelid='asientos'::regclass AND a.attname='viaje_id' AND c.confrelid='viajes'::regclass))
 LOOP
  replacement := 'sgtqr_guard_' || f.conname;
  EXECUTE format('ALTER TABLE %s ADD CONSTRAINT %I FOREIGN KEY (%I) REFERENCES %s(id) ON DELETE RESTRICT',f.conrelid::regclass,replacement,f.attname,f.confrelid::regclass);
  EXECUTE format('ALTER TABLE %s DROP CONSTRAINT %I',f.conrelid::regclass,f.conname);
  EXECUTE format('ALTER TABLE %s RENAME CONSTRAINT %I TO %I',f.conrelid::regclass,replacement,f.conname);
 END LOOP;
END $$;
-- Fecha real opcional. No inferir ni rellenar finalizaciones históricas.
DO $$ BEGIN
 IF EXISTS(SELECT 1 FROM information_schema.columns WHERE table_schema=current_schema() AND table_name='viajes' AND column_name='fecha_finalizacion' AND data_type<>'timestamp with time zone') THEN
  RAISE EXCEPTION 'Tipo de fecha_finalizacion incompatible; confirmar zona horaria antes de migrar';
 END IF;
END $$;
ALTER TABLE viajes ADD COLUMN IF NOT EXISTS fecha_finalizacion timestamptz;
ALTER TABLE tokens ADD COLUMN IF NOT EXISTS cancelado_en timestamptz;
ALTER TABLE tokens ADD COLUMN IF NOT EXISTS cancelacion_motivo text;
ALTER TABLE abono_planes ADD COLUMN IF NOT EXISTS emision_anticipada_autorizada boolean NOT NULL DEFAULT false;
ALTER TABLE abono_planes ADD COLUMN IF NOT EXISTS cancelado_en timestamptz;
ALTER TABLE abono_planes ADD COLUMN IF NOT EXISTS cancelacion_motivo text;
ALTER TABLE abono_movimientos ADD COLUMN IF NOT EXISTS operacion_id varchar(80);
CREATE UNIQUE INDEX IF NOT EXISTS abono_planes_token_id_key ON abono_planes(token_id);
CREATE UNIQUE INDEX IF NOT EXISTS abono_pago_operacion_unica ON abono_movimientos(plan_id,operacion_id);
CREATE UNIQUE INDEX IF NOT EXISTS asientos_viaje_numero_key ON asientos(viaje_id,numero);
CREATE UNIQUE INDEX IF NOT EXISTS asientos_bloqueados_viaje_numero_key ON asientos_bloqueados(viaje_id,numero_asiento);
-- Crear protección nueva ANTES de retirar la anterior. NULL queda protegido conservadoramente.
CREATE UNIQUE INDEX IF NOT EXISTS tickets_asiento_vigente_key ON tickets(asiento_id) WHERE estado IS DISTINCT FROM 'cancelado';
-- IF NOT EXISTS no garantiza definición ni validez de un índice preexistente.
DO $$ BEGIN
 IF NOT EXISTS (
  SELECT 1 FROM pg_index i
  JOIN pg_class idx ON idx.oid=i.indexrelid
  JOIN pg_am am ON am.oid=idx.relam
  JOIN pg_attribute seat ON seat.attrelid=i.indrelid AND seat.attname='asiento_id'
  JOIN pg_attribute state ON state.attrelid=i.indrelid AND state.attname='estado'
  JOIN pg_opclass opc ON opc.oid=i.indclass[0]
  WHERE i.indexrelid=to_regclass('tickets_asiento_vigente_key')
   AND i.indrelid='tickets'::regclass AND am.amname='btree'
   AND i.indisunique AND i.indisvalid AND i.indisready AND i.indislive AND i.indimmediate
   AND i.indnkeyatts=1 AND i.indnatts=1 AND i.indkey[0]=seat.attnum
   AND i.indexprs IS NULL AND opc.opcdefault AND opc.opcintype=seat.atttypid
   AND pg_get_expr(i.indpred,i.indrelid)=format(
    '(estado IS DISTINCT FROM %L::%s)', 'cancelado', format_type(state.atttypid,NULL))
 ) THEN
  RAISE EXCEPTION 'Definición o validez del índice parcial incompatible; se conserva la restricción anterior';
 END IF;
END $$;
ALTER TABLE tickets DROP CONSTRAINT IF EXISTS tickets_asiento_id_key;
ALTER TABLE tickets ALTER COLUMN estado SET NOT NULL;
ALTER TABLE tickets ALTER COLUMN asiento_id SET NOT NULL;
ALTER TABLE tickets ALTER COLUMN token_id SET NOT NULL;
ALTER TABLE tokens ALTER COLUMN capacidad_total SET NOT NULL;
ALTER TABLE tokens ALTER COLUMN capacidad_usada SET NOT NULL;
DO $$ BEGIN
 IF NOT EXISTS(SELECT 1 FROM pg_constraint WHERE conname='abono_cantidad_positiva' AND conrelid='abono_planes'::regclass) THEN
  ALTER TABLE abono_planes ADD CONSTRAINT abono_cantidad_positiva CHECK(cantidad_asientos_proyectados > 0);
 END IF;
 IF NOT EXISTS(SELECT 1 FROM pg_constraint WHERE conname='tokens_capacidad_positiva' AND conrelid='tokens'::regclass) THEN
  ALTER TABLE tokens ADD CONSTRAINT tokens_capacidad_positiva CHECK(capacidad_total > 0);
 END IF;
 IF NOT EXISTS(SELECT 1 FROM pg_constraint WHERE conname='tokens_uso_valido' AND conrelid='tokens'::regclass) THEN
  ALTER TABLE tokens ADD CONSTRAINT tokens_uso_valido CHECK(capacidad_usada >= 0 AND capacidad_usada <= capacidad_total);
 END IF;
END $$;
CREATE TABLE IF NOT EXISTS inventario_eventos (
 id serial PRIMARY KEY, viaje_id integer NOT NULL REFERENCES viajes(id),
 token_id integer REFERENCES tokens(id), plan_id integer REFERENCES abono_planes(id),
 accion varchar(40) NOT NULL, motivo text NOT NULL, datos jsonb NOT NULL,
 creado_en timestamptz NOT NULL DEFAULT now()
);
ALTER TABLE inventario_eventos ADD COLUMN IF NOT EXISTS actor_id integer REFERENCES usuarios(id);
CREATE TABLE IF NOT EXISTS emision_operaciones (
 id serial PRIMARY KEY, token_id integer NOT NULL REFERENCES tokens(id),
 operacion_id varchar(80) NOT NULL, huella varchar(64) NOT NULL, ticket_ids jsonb NOT NULL,
 creado_en timestamptz NOT NULL DEFAULT now(), CONSTRAINT emision_operacion_unica UNIQUE(token_id,operacion_id)
);
ALTER TABLE emision_operaciones ADD COLUMN IF NOT EXISTS notificacion_reclamada boolean NOT NULL DEFAULT false;
CREATE INDEX IF NOT EXISTS tickets_token_idx ON tickets(token_id);
CREATE INDEX IF NOT EXISTS tokens_viaje_idx ON tokens(viaje_id);
CREATE INDEX IF NOT EXISTS abonos_viaje_idx ON abono_planes(viaje_id);
CREATE UNIQUE INDEX IF NOT EXISTS abono_movimiento_id_plan_key ON abono_movimientos(id,plan_id);
CREATE TABLE IF NOT EXISTS abono_correcciones (
 id serial PRIMARY KEY, plan_id integer NOT NULL REFERENCES abono_planes(id), movimiento_id integer NOT NULL,
 monto_anterior numeric(16,2) NOT NULL, monto_nuevo numeric(16,2) NOT NULL,
 motivo text NOT NULL, actor_id integer REFERENCES usuarios(id), operacion_id varchar(80) NOT NULL,
 creado_en timestamptz NOT NULL DEFAULT now(),
 CONSTRAINT abono_correccion_operacion_unica UNIQUE(plan_id,operacion_id),
 CONSTRAINT abono_correccion_pago_plan_fkey FOREIGN KEY(movimiento_id,plan_id) REFERENCES abono_movimientos(id,plan_id),
 CONSTRAINT abono_correccion_montos_validos CHECK(monto_anterior>=0 AND monto_nuevo>=0)
);
CREATE INDEX IF NOT EXISTS abono_correcciones_movimiento_idx ON abono_correcciones(movimiento_id);
COMMIT;

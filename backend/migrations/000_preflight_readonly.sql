-- Diagnóstico estructural, compatible con el esquema anterior y el nuevo.
-- Solo IDs y cantidades: no imprime nombres, contactos, códigos de acceso ni QR.
BEGIN TRANSACTION READ ONLY;
SET LOCAL statement_timeout = '30s';
SELECT id AS token_id, viaje_id, capacidad_total, capacidad_usada
FROM tokens WHERE capacidad_total IS NULL OR capacidad_usada IS NULL
 OR capacidad_total <= 0 OR capacidad_usada < 0 OR capacidad_usada > capacidad_total;
SELECT id AS ticket_id, asiento_id, token_id, estado FROM tickets
WHERE asiento_id IS NULL OR token_id IS NULL OR estado IS NULL;
SELECT asiento_id, count(*) AS vigentes FROM tickets
WHERE estado IS DISTINCT FROM 'cancelado' GROUP BY asiento_id HAVING count(*)>1;
SELECT viaje_id,numero,count(*) AS filas FROM asientos GROUP BY viaje_id,numero HAVING count(*)>1;
SELECT viaje_id,numero_asiento,count(*) AS filas FROM asientos_bloqueados
GROUP BY viaje_id,numero_asiento HAVING count(*)>1;
SELECT token_id, array_agg(id ORDER BY id) AS planes FROM abono_planes
WHERE token_id IS NOT NULL GROUP BY token_id HAVING count(*)>1;
SELECT p.id AS plan_id,p.viaje_id,p.estado,p.cantidad_asientos_proyectados,t.id AS token_id,
 t.viaje_id AS viaje_token,t.capacidad_total
FROM abono_planes p LEFT JOIN tokens t ON p.token_id=t.id
WHERE (p.token_id IS NOT NULL AND (t.id IS NULL OR p.viaje_id<>t.viaje_id
 OR p.cantidad_asientos_proyectados<>t.capacidad_total OR p.estado='cancelado'
 OR to_jsonb(t)->>'cancelado_en' IS NOT NULL))
 OR (p.estado='completado' AND p.token_id IS NULL);
SELECT t.id AS token_id,t.viaje_id,t.capacidad_usada,count(k.id) AS tiquetes_vigentes
FROM tokens t LEFT JOIN tickets k ON k.token_id=t.id AND k.estado IS DISTINCT FROM 'cancelado'
GROUP BY t.id HAVING t.capacidad_usada IS DISTINCT FROM count(k.id);
SELECT k.id AS ticket_id,a.viaje_id AS viaje_asiento,t.viaje_id AS viaje_token
FROM tickets k JOIN asientos a ON a.id=k.asiento_id LEFT JOIN tokens t ON t.id=k.token_id
WHERE t.id IS NULL OR a.viaje_id<>t.viaje_id;
SELECT a.id AS asiento_id,a.viaje_id,a.numero,a.estado
FROM asientos a WHERE
 (a.estado IS DISTINCT FROM 'disponible' AND NOT EXISTS(SELECT 1 FROM tickets k WHERE k.asiento_id=a.id AND k.estado IS DISTINCT FROM 'cancelado'))
 OR (a.estado='disponible' AND EXISTS(SELECT 1 FROM tickets k WHERE k.asiento_id=a.id AND k.estado IS DISTINCT FROM 'cancelado'));
SELECT v.id AS viaje_id,b.capacidad_total,count(a.id) AS asientos
FROM viajes v JOIN buses b ON b.id=v.bus_id LEFT JOIN asientos a ON a.viaje_id=v.id
GROUP BY v.id,b.capacidad_total HAVING b.capacidad_total<>count(a.id);
SELECT p.id AS plan_id,p.viaje_id,p.estado,p.cantidad_asientos_proyectados,p.precio_total,
 coalesce(sum(m.monto),0) AS abonado
FROM abono_planes p LEFT JOIN abono_movimientos m ON m.plan_id=p.id
GROUP BY p.id HAVING p.cantidad_asientos_proyectados IS NULL OR p.cantidad_asientos_proyectados<=0 OR p.precio_total<=0
 OR coalesce(sum(m.monto),0)>p.precio_total OR bool_or(m.monto<=0)
 OR (p.estado='completado' AND coalesce(sum(m.monto),0)<p.precio_total);
-- Listas de trabajo comercial; su presencia NO demuestra duplicidad ni cancelación.
SELECT p.id AS plan_id,p.viaje_id,p.estado,p.cantidad_asientos_proyectados,
 coalesce(sum(m.monto),0) AS abonado
FROM abono_planes p LEFT JOIN abono_movimientos m ON m.plan_id=p.id
WHERE p.token_id IS NULL AND p.estado IN ('activo','completado') GROUP BY p.id ORDER BY p.viaje_id,p.id;
SELECT t.id AS token_id,t.viaje_id,t.capacidad_total-count(k.id) AS pendientes,
 EXISTS(SELECT 1 FROM abono_planes p WHERE p.token_id=t.id) AS vinculado_a_plan
FROM tokens t LEFT JOIN tickets k ON k.token_id=t.id AND k.estado IS DISTINCT FROM 'cancelado'
WHERE to_jsonb(t)->>'cancelado_en' IS NULL GROUP BY t.id
HAVING t.capacidad_total>count(k.id) ORDER BY t.viaje_id,t.id;
-- #18: si ya existe la columna, no reinterpretar silenciosamente su zona.
SELECT column_name,data_type FROM information_schema.columns
WHERE table_schema=current_schema() AND table_name='viajes' AND column_name='fecha_finalizacion'
 AND data_type<>'timestamp with time zone';
-- Las consultas de pagos anteriores muestran importes originales. Si hay ajustes,
-- comprobar además el total efectivo; los originales jamás se sobrescriben.
DO $$ DECLARE row record; BEGIN
 IF to_regclass('public.abono_correcciones') IS NOT NULL THEN
  FOR row IN EXECUTE $q$
   SELECT c.id,c.plan_id,c.movimiento_id FROM abono_correcciones c
   LEFT JOIN abono_movimientos m ON m.id=c.movimiento_id
   WHERE m.id IS NULL OR m.plan_id<>c.plan_id OR c.monto_anterior<0 OR c.monto_nuevo<0
  $q$ LOOP RAISE NOTICE 'Corrección incompatible: id %, plan %, movimiento %',row.id,row.plan_id,row.movimiento_id; END LOOP;
  FOR row IN EXECUTE $q$
   SELECT p.id,p.precio_total,coalesce(sum(m.monto),0)+coalesce((SELECT sum(c.monto_nuevo-c.monto_anterior) FROM abono_correcciones c WHERE c.plan_id=p.id),0) AS abonado
   FROM abono_planes p LEFT JOIN abono_movimientos m ON m.plan_id=p.id GROUP BY p.id
   HAVING coalesce(sum(m.monto),0)+coalesce((SELECT sum(c.monto_nuevo-c.monto_anterior) FROM abono_correcciones c WHERE c.plan_id=p.id),0)>p.precio_total
    OR coalesce(sum(m.monto),0)+coalesce((SELECT sum(c.monto_nuevo-c.monto_anterior) FROM abono_correcciones c WHERE c.plan_id=p.id),0)<0
  $q$ LOOP RAISE NOTICE 'Saldo efectivo a conciliar: plan %, abonado %, precio %',row.id,row.abonado,row.precio_total; END LOOP;
 END IF;
END $$;
COMMIT;

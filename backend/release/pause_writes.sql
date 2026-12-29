-- SOLO VENTANA AUTORIZADA. Sincronizar operadores/escritores antes de ejecutar.
-- Aplicar antes del backup y repetir DESPUÉS de migrar para cubrir tablas nuevas.
BEGIN;
SET LOCAL lock_timeout='5s';
SET LOCAL statement_timeout='30s';
CREATE SCHEMA IF NOT EXISTS sgtqr_release;
CREATE OR REPLACE FUNCTION sgtqr_release.reject_write() RETURNS trigger
LANGUAGE plpgsql AS $$ BEGIN
 RAISE EXCEPTION USING ERRCODE='55000', MESSAGE='SGT-QR temporalmente en mantenimiento';
END $$;
DO $$ DECLARE t text; BEGIN
 FOREACH t IN ARRAY ARRAY['roles','usuarios','buses','viajes','tokens','asientos',
   'tickets','abono_planes','abono_movimientos','asientos_bloqueados',
   'inventario_eventos','emision_operaciones','abono_correcciones'] LOOP
  IF to_regclass(format('public.%I',t)) IS NULL AND t NOT IN ('inventario_eventos','emision_operaciones','abono_correcciones') THEN
   RAISE EXCEPTION 'Falta tabla base %; comprobar conexión antes de continuar',t;
  END IF;
  IF to_regclass(format('public.%I',t)) IS NOT NULL THEN
   EXECUTE format('LOCK TABLE public.%I IN SHARE ROW EXCLUSIVE MODE',t);
   EXECUTE format('DROP TRIGGER IF EXISTS sgtqr_release_write_gate ON public.%I',t);
   EXECUTE format('CREATE TRIGGER sgtqr_release_write_gate BEFORE INSERT OR UPDATE OR DELETE OR TRUNCATE ON public.%I FOR EACH STATEMENT EXECUTE FUNCTION sgtqr_release.reject_write()',t);
   EXECUTE format('ALTER TABLE public.%I ENABLE ALWAYS TRIGGER sgtqr_release_write_gate',t);
  END IF;
 END LOOP;
END $$;
COMMIT;

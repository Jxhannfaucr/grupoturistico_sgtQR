-- SOLO tras ambas versiones compatibles, lecturas y autorización de reapertura.
BEGIN;
SET LOCAL lock_timeout='5s';
SET LOCAL statement_timeout='30s';
DO $$ DECLARE t text; BEGIN
 FOREACH t IN ARRAY ARRAY['roles','usuarios','buses','viajes','tokens','asientos',
   'tickets','abono_planes','abono_movimientos','asientos_bloqueados',
   'inventario_eventos','emision_operaciones','abono_correcciones'] LOOP
  IF to_regclass(format('public.%I',t)) IS NOT NULL THEN
   EXECUTE format('DROP TRIGGER IF EXISTS sgtqr_release_write_gate ON public.%I',t);
  END IF;
 END LOOP;
END $$;
DROP FUNCTION IF EXISTS sgtqr_release.reject_write();
DROP SCHEMA IF EXISTS sgtqr_release;
COMMIT;

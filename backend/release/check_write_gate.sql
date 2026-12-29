-- Comprobación sin ejecutar INSERT/UPDATE/DELETE/TRUNCATE contra producción.
BEGIN TRANSACTION READ ONLY;
DO $$ DECLARE t text; BEGIN
 FOREACH t IN ARRAY ARRAY['roles','usuarios','buses','viajes','tokens','asientos',
   'tickets','abono_planes','abono_movimientos','asientos_bloqueados',
   'inventario_eventos','emision_operaciones','abono_correcciones'] LOOP
  IF to_regclass(format('public.%I',t)) IS NULL AND t NOT IN ('inventario_eventos','emision_operaciones','abono_correcciones') THEN
   RAISE EXCEPTION 'Falta tabla base %; no se confirmó barrera',t;
  END IF;
  IF to_regclass(format('public.%I',t)) IS NOT NULL AND NOT EXISTS (
   SELECT 1 FROM pg_trigger g
   WHERE g.tgrelid=to_regclass(format('public.%I',t))
    AND g.tgname='sgtqr_release_write_gate' AND NOT g.tgisinternal
    AND g.tgenabled='A' AND g.tgtype=62
    AND g.tgqual IS NULL AND g.tgnargs=0
    AND g.tgfoid=to_regprocedure('sgtqr_release.reject_write()')
  ) THEN RAISE EXCEPTION 'Barrera ausente o incompatible en tabla %',t;
  END IF;
 END LOOP;
 IF NOT EXISTS(SELECT 1 FROM pg_proc WHERE oid=to_regprocedure('sgtqr_release.reject_write()')
   AND regexp_replace(prosrc,'\s','','g')=regexp_replace($body$ BEGIN
 RAISE EXCEPTION USING ERRCODE='55000', MESSAGE='SGT-QR temporalmente en mantenimiento';
END $body$,'\s','','g')) THEN
  RAISE EXCEPTION 'Definición de función de mantenimiento incompatible';
 END IF;
END $$;
COMMIT;

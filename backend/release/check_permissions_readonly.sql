-- Ejecutar con la conexión de mantenimiento prevista, solo lectura.
BEGIN TRANSACTION READ ONLY;
SELECT current_setting('server_version') AS postgres_version,
 has_database_privilege(current_database(),'CREATE') AS puede_crear_schema,
 has_schema_privilege('public','CREATE') AS puede_crear_public,
 has_language_privilege('plpgsql','USAGE') AS puede_usar_plpgsql;
SELECT c.relname AS tabla, pg_has_role(c.relowner,'USAGE') AS propietario_o_miembro,
 has_table_privilege(c.oid,'TRIGGER') AS puede_crear_trigger
FROM pg_class c JOIN pg_namespace n ON n.oid=c.relnamespace
WHERE n.nspname='public' AND c.relkind='r' AND c.relname IN
 ('roles','usuarios','buses','viajes','tokens','asientos','tickets','abono_planes',
 'abono_movimientos','asientos_bloqueados','inventario_eventos','emision_operaciones','abono_correcciones')
ORDER BY c.relname;
COMMIT;

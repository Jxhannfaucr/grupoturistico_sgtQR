# Publicación segura — checklist y ensayo

**Estado:** preparación local actualizada con las issues #15–18 y validada mediante ensayo integral. No se ha publicado ni tocado producción. Esperar confirmación de que terminó la operación del viaje del 27/12 y autorización expresa para la ventana, DDL temporal, migración, rotación, commit/push y reapertura. Véase [issues-15-18.md](issues-15-18.md) para los cambios y decisiones de negocio.

Este es el procedimiento vigente de publicación; sustituye las propuestas anteriores que dependían de mantenimiento/SSH de pago o de un canal privado de Render. Conserva la arquitectura y las garantías del parche pendiente.

## Checklist operativo

- [ ] **Autorización y fin del viaje.** Confirmar que terminó la operación, nombrar responsable único y congelar otros pushes, despliegues, SQL editor, importaciones y escritores. Esperar solicitudes/envíos en curso. No basta con que haya pasado la hora de salida.
- [ ] **Conexión y permisos.** Con perfil privado de mantenimiento, comprobar proyecto correcto, versión PostgreSQL y `backend/release/check_permissions_readonly.sql`. Se necesita poder crear esquema/función/triggers y alterar las tablas de aplicación. No otorgar permisos automáticamente ni cambiar contraseñas. Cualquier falta de permisos detiene la ventana.
- [ ] **Pausa efectiva.** Ejecutar `pause_writes.sql` y `check_write_gate.sql` con `ON_ERROR_STOP`. La barrera debe quedar confirmada antes del backup. Si hay timeout/deadlock/error, no asumir que está activa; drenar y revisar. No publicar mientras el bloqueo no esté confirmado.
- [ ] **Backup restaurable y preflight actual.** Exportar aplicación + barrera fuera de Git, verificar checksum y restaurar en destino aislado; validar filas, secuencias y restricciones. Ejecutar el preflight READ ONLY sobre el estado actual congelado. Solo bloquean las incompatibilidades estructurales que realmente aparezcan; no corregirlas mediante borrado o fusión automática.
- [ ] **Migrar y conservar la pausa.** Aplicar la migración exacta del manifiesto; repetir `pause_writes.sql` para incluir las tablas nuevas y comprobar de nuevo. Un error conserva la pausa y detiene la publicación. No incluir DDL/seeds en el arranque.
- [ ] **JWT y versiones coordinadas.** Con autorización específica, preparar nueva `SECRET_KEY` únicamente en Render y usar **Save only**. Publicar el lote de código aprobado; esperar backend **Live** y frontend **Ready** del mismo SHA, con la barrera todavía activa. Confirmar contrato nuevo por lecturas y retirada de procesos/despliegues anteriores. Recargar pestañas antiguas. No depender del orden de finalización entre proveedores.
- [ ] **Reapertura explícita.** Comprobar salud, login, permisos de lectura, mapa, capacidad y estado de ambos despliegues, sin reservas/pagos de prueba en producción. Ejecutar `resume_writes.sql` únicamente al autorizar la reapertura; confirmar por catálogo que ya no quedan triggers de la barrera. Observar la primera operación real, no crear operaciones ficticias.

**Bloqueos pendientes reales:** confirmación de fin del viaje y autorización; permisos/conexión de la ventana; backup de producción restaurado y preflight del estado congelado; aplicación coordinada de migración/JWT/código y comprobación antes de reabrir. El ensayo local de esas operaciones ya pasó. No se declara que una restricción histórica concreta bloquee producción sin un preflight actual.

## Mecanismo para Render/Supabase Free

Se prepararon cuatro scripts en `backend/release/`. Son herramientas temporales de la ventana, no endpoints ni comportamiento nuevo de la aplicación:

- `pause_writes.sql`: transacción con timeouts. Crea función en `sgtqr_release` y triggers **BEFORE STATEMENT / ENABLE ALWAYS** para INSERT, UPDATE, DELETE y TRUNCATE en las 13 tablas conocidas de la aplicación; admite que las tres tablas nuevas aún no existan antes de migrar, incluida `abono_correcciones`. Si falta una tabla base, falla. No toca filas ni secuencias.
- `check_write_gate.sql`: READ ONLY. Verifica cobertura, eventos, estado ALWAYS, función y cuerpo esperado sin intentar una escritura real en producción.
- `resume_writes.sql`: retira solo los triggers/función/esquema de mantenimiento, de forma transaccional. No usa CASCADE ni borra datos. Si queda una dependencia inesperada, falla y revierte.
- `check_permissions_readonly.sql`: verifica permisos y versión sin otorgarlos.

La barrera se guarda en PostgreSQL: no depende del proceso/instancia de Render, del dominio, de las variables, del frontend o del pool de conexiones. Protege también la URL directa de API, los escritores antiguos y sesiones con rol propietario que ejecuten DML ordinario. La aplicación puede responder un error genérico durante mantenimiento; los clientes no deben operar en esa ventana. Ciertos GET antiguos hacían limpieza de filas: también quedan impedidos de escribir.

Las lecturas puras y el DDL de la migración siguen siendo posibles. La barrera no promete detener a un administrador que deliberadamente cambie el DDL/desactive triggers, otras tablas ajenas a la aplicación, otros sistemas, ni correos ya iniciados. Por ello se congelan esos actores y se drenan tareas antes de intervenir. No se usaron privilegios nuevos, rate limits, servicios de pago, SSH ni red privada de Render.

[Render Free no proporciona shell ni tráfico privado entrante](https://render.com/docs/free). En [Supabase Free se recomienda exportación y respaldo externo](https://supabase.com/docs/guides/platform/backups), sin asumir backups diarios/PITR de planes de pago. Los [triggers de PostgreSQL](https://www.postgresql.org/docs/current/sql-createtrigger.html) permiten esta barrera independientemente del hosting.

## Comandos de la ventana — no ejecutados en producción

Perfil libpq `sgtqr-maintenance` preconfigurado por el responsable fuera de Git, TLS y contraseña mediante archivo privado/gestor, sin URIs con secretos en comandos o conversación. Para dump/DDL usar conexión directa o session pooler apropiado; no depender de una sesión compartida de transaction pooling. Confirmar host/proyecto sin publicar su configuración. `psql` no debe cargar un psqlrc local que altere la sesión (`-X`).

```sh
psql -X --dbname='service=sgtqr-maintenance' -v ON_ERROR_STOP=1 -f backend/release/check_permissions_readonly.sql
psql -X --dbname='service=sgtqr-maintenance' -v ON_ERROR_STOP=1 -f backend/release/pause_writes.sql
psql -X --dbname='service=sgtqr-maintenance' -v ON_ERROR_STOP=1 -f backend/release/check_write_gate.sql
```

Revisar cada resultado antes de continuar; no pegar todo el procedimiento como un lote desatendido. La activación es DDL temporal y requiere autorización aunque no modifique registros.

### Respaldo y restauración

Usar cliente pg_dump compatible con la versión real de Supabase, directorio privado nuevo de la ventana y espacio disponible. No crear el respaldo en el repositorio. No asumir que un `pg_restore --list` acredita recuperabilidad.

```sh
umask 077
: "${SGTQR_BACKUP_DIR:?Seleccionar directorio privado de la ventana fuera de Git}"
pg_dump --dbname='service=sgtqr-maintenance' --format=custom --schema=public --schema=sgtqr_release --file="$SGTQR_BACKUP_DIR/sgtqr.dump"
shasum -a 256 "$SGTQR_BACKUP_DIR/sgtqr.dump" > "$SGTQR_BACKUP_DIR/sgtqr.dump.sha256"
pg_restore --list "$SGTQR_BACKUP_DIR/sgtqr.dump" > "$SGTQR_BACKUP_DIR/contents.txt"
```

**Incluir `sgtqr_release` es obligatorio:** el backup de las tablas de public contiene triggers que dependen de esa función. Omitir el esquema produce un respaldo incompleto para este procedimiento. pg_dump no captura objetos globales del clúster, variables Render, contraseñas externas ni archivos de Storage; este es un respaldo de aplicación, no un clon total de Supabase. Conservar aparte la configuración/ACL necesaria mediante un procedimiento seguro, sin registrar sus secretos en el informe.

Restaurar primero en una base **nueva y aislada**, versión compatible, con extensiones/roles/dependencias necesarios. El ensayo usa un PostgreSQL vacío sin datos reales y quita su `public` vacío antes de restaurar, comprobando que está vacío; **esa acción no se ejecuta en producción**. Si la copia real depende de objetos administrados de Supabase, preparar un destino compatible y detenerse ante dependencias faltantes, sin omitir errores ni inventar objetos. Puede usarse `--no-owner --no-acl` solo en la copia de ensayo; esto no valida por sí solo los permisos de producción.

```sh
pg_restore --dbname='service=sgtqr-restore-isolated' --exit-on-error --single-transaction --no-owner --no-acl "$SGTQR_BACKUP_DIR/sgtqr.dump"
```

Confirmar explícitamente que ese perfil apunta al destino aislado. Verificar recuentos, relaciones, importes, QR/códigos sin mostrarlos, secuencias, definición de índices/FK y la barrera restaurada. Retirarla únicamente en la copia para probar operación. La prueba local comparó un digest de todas las filas y las secuencias antes/después de restaurar; los datos del ensayo coincidieron.

No se prepara una restauración destructiva automática sobre producción. Si hubiera que recuperar el respaldo fuente: mantener pausa, obtener autorización independiente, verificar que no hubo operaciones reales posteriores al backup y acordar destino/permisos/objetos dependientes. Una restauración que retire/recree triggers/tablas nunca se ejecuta con escritores operando. No volver a abrir con mezcla de esquema/código viejos y nuevos; preferir corrección hacia delante. Después de nuevas operaciones comerciales no corresponde restaurar un backup antiguo sin conciliarlas.

### Migración definitiva y preflight

Los archivos pendientes `000_preflight_readonly.sql` y `001_unified_capacity.sql` incorporan ahora `abono_correcciones` (importe anterior/nuevo, motivo, actor, fecha e idempotencia), su FK compuesta al pago/plan e índices, y `viajes.fecha_finalizacion timestamptz` opcional. No se rellenan finalizaciones ni se sobrescriben pagos. Si la fecha ya existe con tipo incompatible se exige confirmar su zona horaria antes de migrar. Los avisos financieros originales del preflight se contrastan con los totales efectivos cuando hay ajustes; no equivalen a devoluciones.

El ensayo ejercitó un esquema legado sintético, el preflight y la migración con la barrera activa. El índice parcial se valida efectivamente antes de retirar la unicidad global y las FK se validan antes de retirar cascadas. Las incompatibilidades abortan la transacción completa; no hay backfills comerciales o financieros. Después de migrar, repetir la pausa cubre también la nueva tabla de ajustes antes de arrancar código nuevo.

```sh
psql -X --dbname='service=sgtqr-maintenance' -v ON_ERROR_STOP=1 -f backend/migrations/000_preflight_readonly.sql
# Revisar resultados antes del siguiente comando.
psql -X --dbname='service=sgtqr-maintenance' -v ON_ERROR_STOP=1 -f backend/migrations/001_unified_capacity.sql
psql -X --dbname='service=sgtqr-maintenance' -v ON_ERROR_STOP=1 -f backend/release/pause_writes.sql
psql -X --dbname='service=sgtqr-maintenance' -v ON_ERROR_STOP=1 -f backend/release/check_write_gate.sql
```

No añadir `--single-transaction` a esos scripts: ya delimitan sus transacciones. El backup previo debe estar ensayado y el preflight revisado antes de aplicar el DDL. Una sobrecapacidad comercial histórica o una posible duplicidad sin relación explícita no son razones para borrar registros ni inventar pagos para hacer pasar la migración.

## Rotación JWT — procedimiento controlado pendiente

1. Autorizar expresamente la rotación de la **clave JWT de SGT-QR**, dentro de la ventana con barrera activa. No cambiar `JWT_SECRET`/API keys de Supabase, contraseña PostgreSQL, contraseñas de usuarios, códigos de compra o QR.
2. Generar una clave aleatoria nueva con al menos 256 bits de entropía en un gestor/canal seguro del responsable. No generarla para producción en esta preparación ni imprimirla, pegarla en Git, compartirla en chat o ponerla en `NEXT_PUBLIC_*`.
3. Confirmar que el código a publicar exige `SECRET_KEY` desde entorno, sin fallback literal. La remediación preexistente de config.py debe ser un cambio de seguridad explícito dentro del lote autorizado; separarla de forma que se vuelva a introducir el literal bloquea la publicación.
4. En Render → Environment → `SECRET_KEY`, almacenar la nueva clave usando **Save only**, manteniendo `ALGORITHM` y demás variables. Esa opción guarda sin reiniciar; entra en vigor en el próximo despliegue. No pulsar Save and deploy del código antiguo por accidente. No hay una copia de ese secreto necesaria en Vercel para este frontend.
5. Push autorizado del SHA revisado después de migrar, dejando actuar las integraciones existentes. La barrera sigue activa durante builds, cambio de instancias y eventual solapamiento. Confirmar mismo SHA y nueva configuración efectiva en todas las instancias antes de abrir. Si se dispara otro despliegue o falta la variable, mantener la pausa y detenerse.
6. Verificar una sesión anterior rechazada con 401 y un login nuevo válido. No imprimir JWT. La sesión de usuario se renueva; la clave expuesta no se mantiene en una lista de aceptación ni se restaura para recuperar sesiones. Las lecturas no deben modificar pagos, códigos o QR. El ensayo local confirmó ambos resultados con claves exclusivamente sintéticas.
7. No confundir cambio de clave con borrado del historial de Git: ese historial todavía puede contener el literal anterior. No reescribirlo ni hacer force push como parte de esta ventana. Al quedar invalidada la clave anterior, documentar fecha/responsable y retirar copias operativas obsoletas por el procedimiento autorizado.

La opción [Save only de Render](https://render.com/docs/configure-environment-variables) evita un despliegue prematuro. La vigencia actual de la clave de producción no se comprobó mediante intentos de acceso y no se modificó en esta preparación.

## Compatibilidad y reapertura

No hay un orden garantizado de finalización de Render y Vercel. La coordinación la aporta la barrera persistente: no se permiten escrituras de negocio durante la mezcla transitoria. Los clientes antiguos pueden fallar de forma segura: referencias de operación/motivos obligatorios y PDF público por POST con QR. El backend nuevo necesita la tabla de ajustes y la columna de finalización antes de iniciar; el frontend nuevo necesita los importes efectivos y `admite_ventas`. Esperar ambos despliegues, comprobar contrato de OpenAPI por lectura, salud, acceso autorizado al mapa/capacidad y recargar pestañas. Confirmar el endpoint de corrección y los campos de visibilidad sin realizar ajustes de prueba en producción.

Solo entonces, con autorización para abrir:

```sh
psql -X --dbname='service=sgtqr-maintenance' -v ON_ERROR_STOP=1 -f backend/release/resume_writes.sql
```

Confirmar mediante catálogos que no quedan `sgtqr_release_write_gate` ni la función, y seguir la primera operación **real**. No usar un pago/reserva ficticio como comprobación en producción. Si un despliegue falla, la pausa permanece: no ejecutar resume para intentar resolverlo.

## Evidencia nueva de esta fase

Ensayo local exitoso, sin mocks de API, sin dependency overrides y sin conexión a producción:

- Login UI real con bcrypt/JWT y lectura de roles en PostgreSQL; lote creado por UI, abono pagado por UI con precio especial, corrección de pago con motivo/confirmación, recompletado con el mismo token y capacidad consistente. Cancelación de abono completado por UI conserva los pagos y libera una sola vez.
- Reserva pública UI con bloqueo temporal, PDF autorizado, cancelación/reemisión con QR distinto, rechazo del QR cancelado; token de abono canjeado sin duplicar compromiso.
- PNG 1080×1920 y descarga desde UI con mapa servido por el backend real; rechazo de nueva venta al límite; operador 403, anónimo 401 y viaje cancelado sin emisión/abordaje.
- Barrera comprobada antes/durante migración, sobre todas las tablas después de ella, ante DML directo incluido TRUNCATE y `session_replication_role=replica`, API directa y reinicio. Filas y secuencias permanecieron iguales.
- `pg_dump` custom y `pg_restore` reales en segunda base aislada; mismos datos/secuencias y barrera restaurada.
- Reinicio con otra clave sintética: sesión anterior 401, login nuevo 200, datos/QR idénticos y pausa todavía activa. Retirada explícita de barrera y venta API nuevamente permitida.
- Chromium escritorio, Android emulado y WebKit iPhone emulado aprobados; no son dispositivos físicos. TypeScript y build local aprobados. Se ejecutaron casos específicos de las cuatro issues y regresiones relevantes de capacidad, reemisión, integridad, seguridad y migración; no se repitió la auditoría forense de ningún viaje.

Reproducir en el equipo local actual, con dependencias de prueba existentes, puertos libres 5009/3010 y frontend compilado para esa API:

```sh
cd frontend
NEXT_PUBLIC_API_URL=http://127.0.0.1:5009 NEXT_TELEMETRY_DISABLED=1 npm run build
cd ..
PYTHONPATH=backend /private/tmp/sgtqr-test-venv/bin/python backend/tests/release_stack.py
```

Harness: `backend/tests/release_stack.py`. Navegador: `frontend/tests/release/full-stack.spec.ts` y `playwright.release.config.ts`. Artefactos y claves aleatorias de prueba permanecen en un directorio privado `/private/tmp/sgtqr-release-*`; el harness cierra ambos servidores al terminar. El ensayo usa datos sintéticos y permisos de un PostgreSQL local: no sustituye comprobar permisos, preflight y restauración del backup **real** de Supabase en la ventana autorizada.

### Cierre del ensayo

Reporte integral actualizado: `/private/tmp/sgtqr-release-rp2en6p1/report.json` — **PASS**, tres navegadores. También se descargó el PDF desde la pantalla pública real y se comprobó escaneo válido con rol operador seguido de rechazo del segundo abordaje. Los hashes de `backend/release/manifest.sha256` se actualizan con los seis SQL revisados; comprobarlos desde la raíz con `shasum -a 256 -c backend/release/manifest.sha256` antes de la ventana. Sin staging, archivos privados rastreados, commit, push, despliegues ni operaciones en producción.

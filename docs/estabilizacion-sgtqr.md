> Publicación vigente: seguir `docs/publicacion-segura.md` y los scripts de `backend/release/`. Las propuestas anteriores de pausa/backup quedan sustituidas por ese procedimiento para Free.

# Estabilización local SGT-QR — diciembre de 2026

Este documento sustituye las descripciones de comportamiento anteriores cuando difieran. La evidencia forense detallada y los importes reales se conservan fuera de Git, en un informe privado local. No se han cambiado datos, variables, credenciales o infraestructura de producción. No hay commit, push ni despliegue.

## Trabajo conservado

Se mantienen el servicio central de capacidad, bloqueo por viaje en PostgreSQL, índice único parcial y verificación efectiva de su definición, historial ORM de tiquetes, cancelación/reemisión idempotente, protección ante sobrecapacidad histórica, cancelación comercial sin borrar pagos, pruebas aisladas y diseño/exportación PNG existentes. Se conservan aparte README, `.dockerignore` y la remediación JWT preexistentes.

## Correcciones adicionales

| Hallazgo | Gravedad / certeza | Corrección local y evidencia |
| --- | --- | --- |
| Escanear QR sin validar la cancelación del viaje | Crítica / código confirmado; no se intentó abordar en producción | Se bloquean QR de viaje o token cancelado antes de modificar estado. Regresión de cancelación y carreras con escaneo. |
| PDF público por viaje/asiento sin autorización | Crítica / ruta confirmada; explotación no investigada | POST público exige todos los QR vigentes solicitados, en el cuerpo. GET por asientos queda administrativo. No se envían QR en URL. Pruebas 401/404 y PDF permitido con su QR. |
| Gestión de usuarios sin autenticación y administración sin separación de roles | Crítica / código confirmado | Dependencias admin/superadmin para cuentas, roles e inventario. Operador solo escaneo e historial de abordaje. Pruebas 403 sin mutaciones. No cambia usuarios ni roles existentes. |
| Pagos borrados en cascada al eliminar planes | Alta / FK real y ORM confirmados | Se quita `delete-orphan`; se refuerzan FK destructivas de planes/viajes a RESTRICT en la migración. Nueva FK validada antes de retirar la anterior. Prueba de esquema legado y borrado SQL/ORM rechazado conservando pagos. |
| Cancelación de viaje con borrado físico si estaba vacío y bloqueos persistentes | Alta / código confirmado | Cancelación siempre lógica, transacción central, motivo obligatorio, actor y evento; limpia bloqueos, conserva asientos, planes, tokens, pagos y tiquetes. Reintento sin efectos adicionales. |
| Vincular un lote a un abono impago permitía emitir antes de completar el pago | Alta / código confirmado | Confirmación documental explícita de titularidad. Pago real comprobado antes de emitir, o excepción anticipada explícita, administrativa y auditada. No simula movimientos. |
| PNG ofrecía asientos físicos ya comprometidos | Alta / código confirmado | Contrato comercial obligatorio en el mapa. PNG cuenta plazas para nuevas ventas; verde significa sin asignar y puede estar comprometido. Falla de forma segura con backend antiguo o viaje cancelado. |
| Reintentos perdían referencia al recargar | Alta / reproducción local | Referencias exigidas en nuevos pagos/emisiones. Se conserva en sessionStorage únicamente ID y huella, sin datos de pasajeros, códigos o QR. Si no puede guardarse, no se envía. Misma intención conserva ID, importe/selección diferente genera otro. |
| Reintentar una emisión podía repetir el correo | Media / código confirmado | Reclamación durable del envío en recibo de emisión, antes de programar la tarea. Reintento no duplica correo. Proveedor sustituido por doble en pruebas. |
| Conteo de QR presentado como ingreso financiero | Alta / diseño confirmado | Dashboard suma movimientos de abonos registrados, incluidos históricos; no inventa cobros de compras directas ni devoluciones. Valor por asiento a tarifa actual se rotula referencial. Prueba con precio especial distinto de tarifa del viaje. |
| Datos interpolados sin codificar en HTML administrativo/PDF | Alta / riesgo confirmado en código; no hay evidencia de explotación | Codificación de campos, títulos de texto, autoescape en plantillas. Prueba del codificador; no se afirma una explotación real. |
| Códigos/datos en logs y errores | Alta / código confirmado | Filtro de access log para códigos y consultas, errores genéricos sin traceback de aplicación al cliente, correo sin destinatario ni excepción completa, salud sin host de BD. Pruebas de mensajes y filtro. Los logs de infraestructura externos requieren revisión independiente. |
| Listados usaban UTC sobre horas locales | Media / código confirmado | Filtros de operación alineados con hora local de viaje. No modifica fechas almacenadas. |

## Contratos y operación

- Cancelar viaje exige `{motivo}`. No devuelve dinero, cancela registros hijos ni traslada compras: bloquea emisión, pagos nuevos, venta, selección y abordaje por el estado del viaje. Los registros conservan su estado histórico.
- Cancelar tiquete permite recolocación; cancelar plan/lote termina el compromiso. Un QR viejo jamás revive. No se permite cancelar un tiquete escaneado como forma de liberar capacidad.
- Vincular lote exige `titularidad_confirmada: true`, mismo viaje, misma cantidad, estados compatibles y un solo plan dueño. Opcional `autorizar_emision_anticipada: true` con motivo permite una excepción comercial sin fingir pago. Se usa solo después de confirmar evidencias. No equivale a verificar identidad automáticamente: no existe FK de cliente que lo permita.
- Cambiar cantidad de lote exige motivo, no baja de tiquetes vigentes, no rompe el plan vinculado y valida crecimiento. Reducir capacidad es liberación parcial autorizada de derechos, no corrección cosmética de un indicador. No altera dinero.
- El mapa administrativo expone capacidad total, tiquetes vigentes, físicos sin asignar, pendientes por lotes/abonos, comprometidos, nuevas ventas e incidencias. El PNG recibe solo destino, fecha, numeración, estados físicos y cantidades comerciales; sin personas, pagos, tokens o IDs internos.
- Las consultas de mapa cargan tokens relacionados en bloque; una regresión limita su número para un bus de 65 asientos. No se añadieron paquetes de producción, servicios, workers ni consultas periódicas.
- Los 65 asientos son normales y las reglas se aplican a capacidades variables. No hay exclusiones de equipaje ni lógica para un viaje específico.

## Migración y compatibilidad

Aplicar la versión actual de `backend/migrations/001_unified_capacity.sql`, manualmente y en ventana autorizada. Añade también `abono_planes.emision_anticipada_autorizada`, `inventario_eventos.actor_id` y `emision_operaciones.notificacion_reclamada`; refuerza las FK destructivas observadas. No backfillea relaciones, pagos, devoluciones ni excepciones anticipadas y no modifica silenciosamente viajes cancelados.

Las nuevas restricciones se validan dentro de la misma transacción antes de retirar las anteriores. Un fallo revierte también las modificaciones de FK. Las anomalías estructurales bloqueantes y comerciales pendientes siguen descritas en `capacidad-y-reemision.md`. Las FK nuevas también se detienen ante relaciones huérfanas incompatibles: no reparar por eliminación automática.

Compatibilidad deliberada: los pagos/emisiones requieren referencia; cancelar viaje y editar cantidad requieren motivo; el PDF público utiliza POST con hashes. Las pestañas/clientes antiguos pueden recibir 401/409/422 y deben recargarse. La publicación debe coordinar backend, frontend y esquema; no puede hacerse como despliegue ordinario sin ventana.

## Límites que requieren decisiones humanas

1. **Varias compras o compra distribuida:** la arquitectura actual representa un plan con un lote de igual cantidad. No representa con seguridad varios planes/lotes como fracciones de una misma compra. Rechaza vínculo parcial y conserva los compromisos separados. No fusiona por nombres o teléfonos.
2. Propuesta posterior, fuera de esta implementación: entidad comercial con cantidad y precio acordados, pagos vinculados y asignaciones por unidad a planes/lotes/tiquetes, límites y unicidad transaccionales. Migración solo con evidencia y aprobación por caso; nunca inferir retrospectivamente parentesco de compras.
3. **Contabilidad de compras directas y reembolsos:** el esquema no tiene un libro fiable de cobros directos/devoluciones. Por eso no se deducen de emitir/cancelar QR. La suma de movimientos es registro de sistema, no certificación bancaria. Copias manuales de pagos entre viajes necesitan conciliación humana y no se deduplican automáticamente.
4. **Traslado/reprogramación:** no se implementó. Cancelar un viaje y recrearlo no transfiere reservas ni dinero. Antes de registrar en el nuevo viaje hay que documentar qué derecho y pago se reconoce, invalidar el uso operativo anterior y evitar volver a cobrar/comunicar por error. No se han comparado pasajeros del nuevo viaje ni aplicado traslados.
5. **Idempotencia:** una referencia protege el mismo envío. Un administrador que crea intencionalmente otra referencia o abre otra pestaña debe comprobar el estado; no se puede inferir si dos pagos del mismo importe son distintos. No se almacenan formularios/QR en el navegador. Un correo reclamado puede quedar sin entregar si el proceso/proveedor falla; requiere revisión y reenvío controlado, no reemisión del tiquete.
6. **JWT:** la remediación de lectura desde entorno se conserva. Hay literales/fallbacks históricos: revisar vigencia y rotar de manera explícita posteriormente. No se ha cambiado la clave de producción ni demostrado su vigencia mediante intentos de acceso.
7. Las escrituras externas con permisos de base de datos pueden eludir bloqueos de aplicación. RESTRICT protege cascadas, no impide a un administrador de BD borrar explícitamente registros hijos. Hace falta disciplina operativa, respaldo y permisos mínimos; no se modificó infraestructura.
8. No se agregaron rate limits ni un sistema nuevo de identidad de clientes. Los bloqueos temporales públicos no son derechos comerciales. Las pruebas móviles usan emulación, no dispositivos físicos. No se ha certificado el SHA en ejecución de Render.

## Publicación posterior al viaje operativo

No publicar antes de que el administrador confirme que terminó la operación del viaje de reemplazo. El procedimiento completo sigue en `capacidad-y-reemision.md`: copia aislada de datos autorizada → conciliación de bloqueos estructurales → backup restaurable → barrera real de API/escritores → drenar operaciones → preflight READ ONLY → migración manual → push expresamente autorizado → ambos despliegues del mismo SHA bajo mantenimiento → lecturas y recarga de clientes → reapertura.

En infraestructura gratuita, no asumir que existe Maintenance Mode de Render. Antes de autorizar una ventana se necesita un mecanismo demostrado que bloquee también la URL directa de API y otros escritores, no solo una pantalla de Vercel. Esta implementación no agrega esa infraestructura ni la cambia.

No restaurar la unicidad global tras reemitir ni volver al código anterior con ventas abiertas. Un fallo mantiene la barrera; restauraciones de datos, conciliaciones y rotación de credenciales requieren autorización independiente. No poner DDL o seeds en el arranque de Docker.

Referencias técnicas: [FK y efectos de borrado PostgreSQL](https://www.postgresql.org/docs/current/ddl-constraints.html), [autorización explícita en FastAPI](https://fastapi.tiangolo.com/advanced/security/oauth2-scopes/). La evidencia de defectos y pruebas procede del código y PostgreSQL aislado; estas fuentes describen los mecanismos, no acreditan hechos de producción.

## Resultado final y archivos principales

- **74 pruebas de backend aprobadas**, PostgreSQL real efímero: migración, cascadas, permisos, cantidades, pagos, cancelación/reemisión, viajes cancelados, bloqueos, QR/PDF, idempotencia, precios especiales y concurrencia. Incluye el listado de viajes coherente con tiquetes reales aun cuando el estado físico heredado sea incorrecto, la limpieza de bloqueos en viajes ya cancelados y el cambio de bus vacío sin arrastrar selecciones.
- **66 validaciones de navegador aprobadas**: suite de 63 casos más 3 casos de cancelación completa con motivo sobre la compilación actualizada. Chromium escritorio, Pixel 7 emulado y WebKit/iPhone 13 emulado. Exportación PNG 1080×1920 y privacidad conservadas.
- TypeScript (`npx tsc --noEmit`), compilación de producción y `git diff --check`: aprobados. La compilación de Next omite su validación integrada de tipos por configuración existente; se ejecutó TypeScript explícitamente.
- 14 advertencias de dependencias existentes en pytest, sin fallos. Sin pruebas de escritura en producción, teléfonos físicos ni envío real de correo.
- Sin archivos privados rastreados ni staging. Informe y evidencia forenses fuera de Git, permisos 0600. Frontend usado para pruebas cerrado al terminar; no se dejó una aplicación local apuntando a la BD de producción con el esquema nuevo sin migrar.

Áreas revisables: modelos y `migrations/001_unified_capacity.sql`; servicios de capacidad/abonos/tokens/tiquetes/estadísticas/correo; rutas de permisos, viaje y documentos; formularios administrativos y flujo público de confirmación; contrato/renderizador PNG; helpers de errores, HTML y referencias de operación; tests PostgreSQL y Playwright. Los archivos privados y los cambios previos de JWT/README/`.dockerignore` no deben mezclarse automáticamente en una publicación.

> Publicación vigente: seguir `docs/publicacion-segura.md` y los scripts de `backend/release/`. Las propuestas anteriores de pausa/backup quedan sustituidas por ese procedimiento para Free.

# Capacidad y reemisión: implementación local y publicación pendiente

No se han consultado ni modificado datos de producción durante esta implementación. No se han ejecutado migraciones remotas, commits, pushes ni despliegues. Se conservan aparte los cambios locales preexistentes de README, JWT y `.dockerignore`.

## Reglas implementadas

- Los **65 asientos** son normales, incluidos 5–8. No existe exclusión por equipaje.
- Un compromiso se origina al crear un lote de compra directa o un plan de abono. El plan reserva N plazas desde su creación, aunque no tenga pagos; no selecciona asientos físicos.
- `AbonoPlan.token_id` identifica expresamente el mismo compromiso. Es único. Plan → token → tiquetes mantiene N plazas, sin sumarlas de nuevo. Coincidencias de nombre, contacto, fecha o cantidad **no establecen identidad**.
- Capacidad comprometida: lotes activos (incluidos sus tiquetes y planes vinculados) + planes vigentes sin lote activo del mismo viaje + tiquetes/anomalías sin compromiso consistente. Para una cantidad histórica discrepante se conserva el máximo entre cantidad del plan, lote y tiquetes vigentes. No se borran ni reducen compras para maquillar el indicador.
- Los estados físicos sin tiquete se señalan para conciliación. Si tienen FK a un lote del viaje quedan dentro de ese compromiso, hasta el máximo necesario; sin ese vínculo se mantienen como compromiso adicional conservador. Los bloqueos temporales de selección no son ventas ni compromisos nuevos.
- Dashboard, creación de planes/lotes y modificación de cantidades usan `capacidad_service`. Ambos checkouts usan `reservar_asientos` y validan el saldo del mismo lote, las filas reales de tiquetes y la disponibilidad física.
- Todas las mutaciones del inventario bloquean primero la fila del viaje (`SELECT FOR UPDATE`). Luego bloquean plan/lote/asientos/tiquetes cuando corresponde. Las lecturas agregadas toman un bloqueo compartido por viaje, en orden, para no mezclar etapas durante una conversión concurrente. Con PostgreSQL **READ COMMITTED**, la siguiente operación ve el commit anterior antes de validar capacidad. No hay commits intermedios al pagar y convertir un abono.
- Una emisión de varios asientos es atómica. Los bloqueos deben pertenecer a la sesión y no haber vencido en el checkout con selección temporal. El checkout directo también respeta bloqueos ajenos. No se eliminan bloqueos desde un GET.
- Pagos y emisiones aceptan `operacion_id` para reintentos. El frontend conserva la referencia en memoria al reintentar el mismo envío fallido. Si cambia la selección/importe, utiliza otra referencia. Tras recargar la página se debe revisar el estado antes de repetir un pago cuya respuesta se perdió.
- Un índice único parcial permite varios tiquetes cancelados históricos y **solo uno vigente por asiento**; un QR escaneado sigue ocupándolo. El ORM expone `asiento.tickets` como historial.
- Cancelar un tiquete invalida ese QR, libera el asiento físico y devuelve un uso al lote para recolocación. **No libera el compromiso comercial**. Repetir la cancelación no vuelve a restar usos ni libera un asiento recolocado. Un QR cancelado nunca revive.
- Cancelar definitivamente un lote/plan exige motivo y ausencia de tiquetes vigentes, conserva tokens, QR, pagos y un evento de inventario. Un lote de abono se cancela desde el plan. Las devoluciones de dinero requieren conciliación separada: no se inventan ni se revierten pagos automáticamente.
- Cambiar la capacidad de un bus con viajes o el bus de un viaje con compromisos/historial requiere conciliación específica. Cancelar un viaje con historial conserva sus registros; no anula silenciosamente obligaciones ni pagos.
- Los errores SQL se traducen a conflicto de disponibilidad o mensaje genérico con referencia. La validación no devuelve valores de entrada; el frontend tampoco muestra detalles de respuestas 5xx.

## Esquema y compatibilidad

`backend/migrations/001_unified_capacity.sql` es **manual** y transaccional; el inicio de la API no ejecuta DDL. Incluye:

1. Índice `tickets_asiento_vigente_key` antes de retirar `tickets_asiento_id_key`; mantiene las FK, filas y QR históricos.
2. Unicidad de número de asiento y de bloqueo temporal por viaje; unicidad del lote vinculado a un plan.
3. Fechas/motivos de cancelación en lotes/planes, contadores no nulos y checks de capacidad del lote.
4. Referencias de reintento de pagos y tabla de recibos `emision_operaciones`.
5. `inventario_eventos`: acciones y motivos con datos estructurados limitados a IDs/cantidades; sin copiar pasajeros, QR ni códigos de acceso. Los motivos de texto libre son información administrativa privada. Incluye índices de consulta por viaje/token.

La migración **falla y revierte completa** ante contadores imposibles, tiquetes incompletos, planes que comparten lote, números/bloqueos repetidos o tiquetes vigentes duplicados. No corrige datos ni fusiona compras. No existe ejecución automática de conciliación.

## Conciliación histórica antes de publicar

1. Obtener respaldo y revisar una copia aislada actualizada mediante acceso autorizado, manteniendo sus datos privados. Ejecutar `000_preflight_readonly.sql` sobre esa copia. Solo devuelve IDs/estados/cantidades/importes; la transacción es READ ONLY y no devuelve contactos, QR ni códigos.
2. Separar bloqueos estructurales de la migración de inconsistencias comerciales que requieren decisión humana. Registrar por caso: plan/lote/tiquete/asiento, evidencia, decisión del administrador, cantidad legítima, pagos registrados y efectos esperados. No deducir cancelaciones porque un plan no tenga pagos.
3. Ante posibles duplicidades, mantener ambas obligaciones hasta confirmar comprobantes, intención de compra y tiquetes. Las etiquetas de informes privados **no deben usarse como IDs SQL**. Si representan la misma compra y tienen cantidades iguales, la operación administrativa `PUT /api/abonos/{plan_id}/lote` con `token_id` y `motivo` los vincula explícitamente; no cambia pagos ni tiquetes y no crea otro token. Rechaza otro viaje, otro plan dueño o cantidades distintas. Si son compras diferentes, no vincular.
4. Ante cantidades distintas entre un plan y su lote, confirmar el vínculo, la cantidad legítima y los comprobantes antes de usar `PUT /api/tokens/{id}` con `capacidad_total` para ajustar el lote al plan sin duplicar el compromiso. Verificar otros tokens/tiquetes; no ejecutar la corrección si cubre otro compromiso. El sistema no genera automáticamente capacidad adicional por coincidencia de comprador.
5. Lotes sin usar: conservar los compromisos vigentes. Cancelar solo los confirmados como anulados, con motivo; primero cancelar sus tiquetes si existen. Los espacios de planes sin pagos no se eliminan por defecto ni se descuentan por segunda vez al vincular un lote.
6. Estados físicos, contadores incoherentes, vínculos erróneos, pagos excesivos o un token compartido por varios planes necesitan una propuesta puntual y autorización sobre los IDs reales. No hay script genérico que repare estos casos. Cualquier ajuste de mapa/contador debe preservar el historial, comprobar tiquetes vigentes y bloquear el viaje dentro de una transacción.
7. Después de migrar una copia, usar `GET /api/viajes/{id}/capacidad` autenticado: devuelve capacidad, emitidos, comprometidos, pendientes, disponibles e incidencias con IDs. Repetir la conciliación hasta explicar todas las diferencias. Si el compromiso supera la capacidad física, no crear ventas; resolver con el administrador sin eliminar registros válidos. La capacidad corresponde a los asientos reales del viaje, sin exclusiones automáticas por equipaje.

## Pruebas locales reproducibles

Usar Python 3.12 con las dependencias normales del backend y `backend/requirements-test.txt`. Ese archivo añade `pytest`, `httpx` y `pgserver` solo para pruebas; no modifica dependencias de producción. En Linux/macOS, `pgserver` crea un PostgreSQL efímero por socket privado dentro del directorio temporal. Las pruebas fuerzan `PYTHON_DOTENV_DISABLED=1`, reemplazan la URL de base por ese socket y vacían la configuración de correo antes de importar la aplicación.

```sh
PYTHONPATH=backend python -m pytest -q backend/tests
cd frontend
npx tsc --noEmit
NEXT_TELEMETRY_DISABLED=1 npm run build
```

Los tests no envían correos ni llaman al backend/BD de producción. Cubren 65 plazas (incluidas 5–8), transiciones y pagos parciales, reintentos, rollback integral, sobrepago, vínculos explícitos y ambiguos, cancelación/reemisión, QR antiguos, mapa público, ambas rutas HTTP, conflictos de capacidad/asiento/uso/pagos concurrentes y migración desde esquema antiguo (incluido rollback y repetición). Las pruebas de navegador interceptan todas las APIs y usan datos simulados.

## Publicación futura, únicamente con autorización

1. Revisar diff y separar los cambios locales previos. Incluir solo código, pruebas, migraciones y documentación de esta tarea. Confirmar ausencia de `.env`, secretos, volcados y reportes privados. No mezclar la tarea JWT pendiente.
2. Conciliar primero en una copia aislada; probar migración y flujos con esa copia. Respaldar producción y acordar ventana sin escrituras; no ejecutar versión vieja y nueva simultáneamente durante el cambio. Verificar el aislamiento READ COMMITTED y que las escrituras de inventario pasen por esta API, sin scripts externos que omitan sus bloqueos.
3. Con autorización adicional para esa ventana y cada corrección histórica, pausar escrituras de aplicación, ejecutar preflight READ ONLY y luego **la migración manual** con `ON_ERROR_STOP`. Si falla o hay evidencia incompleta, detenerse; no forzar ni inventar valores.
4. Publicar backend y frontend compatibles con el esquema ya migrado. No habilitar DDL, seeds ni tareas de conciliación en el arranque. La infraestructura y los secretos existentes no requieren cambios por esta implementación.
5. Antes de reabrir ventas, verificar versión y disponibilidad mediante lecturas: salud, mapa, dashboard y capacidad; comparar IDs/cantidades con la conciliación aprobada. Las pruebas de escritura se mantienen en la base aislada.
6. Si algo falla, mantener las escrituras pausadas y corregir hacia delante. **No restaurar la unicidad global** después de reemitir: ya habrá varios tiquetes históricos por asiento. Volver solo al código viejo también reintroduce la contabilidad defectuosa; un rollback de datos exigiría respaldo, revisión de operaciones posteriores y autorización independiente.

Limitaciones: los datos históricos ambiguos necesitan confirmación del administrador; el código no puede determinar la intención de compras a partir de contactos. Un fallo del proveedor de correo no revierte una emisión confirmada y su entrega debe revisarse por separado. No se ha validado un despliegue ni se ha ejecutado esta migración contra producción.

## Resultado de validación local

- 40 pruebas de integración PostgreSQL: aprobadas.
- 54 pruebas Playwright: aprobadas en Chromium de escritorio, Pixel 7 emulado y WebKit/iPhone 13 emulado, incluidas las regresiones de exportación PNG y privacidad. No se probaron teléfonos físicos durante esta tarea.
- `npx tsc --noEmit`, compilación de producción Next.js y `git diff --check`: aprobados.
- Preflight probado antes/después de migrar; migración repetible, conservación de QR/historial y rollback ante inconsistencias verificados con datos sintéticos.
- `.env`, `.env.*` y `.vercel/` excluidos; ningún archivo privado de esos tipos rastreado y ningún archivo en staging. Sin cambios a variables/credenciales o infraestructura de producción.

## Comprobaciones finales solicitadas antes de autorizar producción

### Sobrecapacidad histórica e índice efectivo

Prueba sintética de **65 asientos / 70 compromisos**: dos lotes históricos de 64 y 4 plazas más un abono de 2. Se rechazaron nuevos lotes y planes con HTTP 409. Los lotes existentes emitieron sobre asientos libres; el abono se completó y emitió sin pasar de 70 compromisos. Se llenaron los 65 asientos y una emisión adicional sobre asiento ocupado fue rechazada. Las cinco obligaciones restantes no se borraron. Esto prueba un estado heredado, no la aceptación de viajes pasados/cancelados: la emisión sigue exigiendo viaje abierto.

La migración comprueba en `pg_index`/catálogos, **antes del DROP**: tabla, método btree, unicidad inmediata, validez, disponibilidad y vigencia del índice, una sola columna `asiento_id`, ausencia de expresiones, clase de operador predeterminada del tipo del asiento y predicado descompilado exacto `estado IS DISTINCT FROM 'cancelado'` con su tipo real. Si un índice del mismo nombre no cumple, aborta la transacción completa; no se reconstruye ni se elimina silenciosamente.

Validación adicional: **17 pruebas del archivo de migración/API aprobadas**, entre ellas el caso 65/70, conservación/reemisión, repetición de migración y cinco definiciones incorrectas (no único, global, predicado solo válido, columna incorrecta y clave compuesta). Todas las definiciones incorrectas conservaron la restricción anterior y revirtieron las columnas nuevas. Sin cambios al código de aplicación en esta etapa.

### Secuencia concreta de la ventana (todavía no ejecutada)

1. **Antes de cualquier push a main:** el responsable confirma ventana, SHA revisado, permisos y mecanismo de bloqueo del backend. Congelar pushes/merges de todos los colaboradores; resolver/cancelar despliegues ya pendientes. No se confía en que Render termine antes que Vercel. No conectar previews a producción para pruebas de escritura.
2. **Barrera de tráfico:** si el servicio Render es de pago, en su Dashboard → servicio → Settings → Maintenance Mode, activar mantenimiento. Comprobar 503 en dominio propio y URL directa `onrender.com`, incluyendo POST de prueba sin datos de negocio a una ruta inexistente. Detener también clientes privados, tareas/cron u otros escritores si existen; esperar solicitudes/transacciones y trabajos previos hasta que terminen. Verificar con lecturas de `pg_stat_activity` que no haya operaciones de aplicación en curso ni transacciones abiertas que puedan escribir después. Las sondas de salud SELECT 1 son inocuas. No se ha confirmado el plan de Render ni este mecanismo en la cuenta real. Si mantenimiento no está disponible o no cubre todos los escritores, **no publicar**: hace falta acordar y autorizar otra barrera de API primero. Una página de mantenimiento en Vercel no sustituye este bloqueo.
3. **Respaldo posterior al último commit de negocio:** comprobar el respaldo/fecha o punto recuperable existente en Supabase Dashboard → Database → Backups; no activar PITR ni cambiar el plan. Además, crear un dump lógico actualizado del esquema de aplicación, datos y secuencias, guardado fuera del repositorio con permisos privados. Ejemplo de comandos para el operador, usando un perfil libpq `sgtqr-maintenance` preconfigurado fuera de Git (sin claves en comandos o conversación):

   ```sh
   umask 077
   pg_dump --dbname='service=sgtqr-maintenance' --schema=public --schema=sgtqr_release --format=custom --file="$SGTQR_BACKUP_DIR/sgtqr-pre-migration.dump"
   pg_restore --list "$SGTQR_BACKUP_DIR/sgtqr-pre-migration.dump" > "$SGTQR_BACKUP_DIR/sgtqr-pre-migration.contents"
   ```

   El directorio debe ser privado, nuevo para la ventana y ajeno a Git. El dump de `public` cubre los objetos de esta migración; **no sustituye** un respaldo completo del proyecto Supabase, roles ni objetos de Storage. Registrar fecha, tamaño y checksum. Restaurar en PostgreSQL **aislado**, con un rol local compatible y sin llamadas de aplicación a proveedores externos; verificar cantidades, pagos, relaciones, QR y secuencias. Un listado del archivo por sí solo no prueba que se pueda restaurar. Si el dump, el respaldo o su ensayo de restauración falla, detener la ventana.
4. **Preflight y migración manual**, conservando la barrera de tráfico y sin ejecutar backend viejo contra operaciones de negocio durante el cambio:

   ```sh
   psql -X --dbname='service=sgtqr-maintenance' -v ON_ERROR_STOP=1 -f backend/migrations/000_preflight_readonly.sql
   psql -X --dbname='service=sgtqr-maintenance' -v ON_ERROR_STOP=1 -f backend/migrations/001_unified_capacity.sql
   ```

   El operador revisa los resultados del primer comando **antes** de ejecutar el segundo. No ejecutarlos como un lote desatendido ni agregar `--single-transaction`: cada archivo ya delimita su transacción. No cambiar credenciales, aislamiento global ni variables para esta operación. Un error/timeout conserva la barrera y obliga a revisar; no reintentar ignorando errores.
5. **Solo después del COMMIT de la migración:** con autorización explícita de commit/push, publicar el SHA aprobado en main. Los despliegues automáticos existentes pueden construir en paralelo. Mantener el bloqueo de API hasta ver **Render Live y Vercel Ready para ese mismo SHA**, confirmar retirada de instancias antiguas y ausencia de despliegues anteriores pendientes. Durante el solapamiento de procesos del despliegue de Render no se permite tráfico de negocio a ninguno: el orden de finalización de proveedores no actúa como protección. El arranque existente de Docker ejecuta uvicorn, no esta migración, seeds ni conciliaciones.
6. Validar por canal privado autorizado lecturas de salud, mapa, dashboard y capacidad del backend nuevo mientras la API pública sigue bloqueada. Si no existe ese canal, acordarlo antes de iniciar la ventana; no levantar mantenimiento para descubrir si el despliegue es correcto. Verificar en el frontend publicado la versión y pedir recargar pestañas antiguas. Reabrir solo cuando ambos despliegues y las lecturas coincidan con la conciliación aprobada. No efectuar ventas/pagos de prueba en producción. Si falla un despliegue, mantener mantenimiento; no devolver tráfico a una mezcla de versiones ni restaurar la unicidad global.

Esta secuencia coordina la integración Git existente **mediante una ventana sin tráfico**, sin asumir un orden entre Render y Vercel ni cambiar sus variables. No demuestra que la cuenta ya tenga los permisos, plan, canal privado y backup necesarios: corresponde al responsable confirmarlos antes de autorizar ejecución.

Fuentes operativas consultadas: [mantenimiento Render (solo servicios de pago, permite todavía tráfico privado/SSH)](https://render.com/docs/maintenance-mode), [deploys automáticos y solapamiento de versiones en Render](https://render.com/docs/deploys), [promoción automática Vercel desde la rama de producción](https://vercel.com/docs/git), [respaldos y recuperación Supabase](https://supabase.com/docs/guides/platform/backups).

### Bloqueos estructurales frente a conciliación posterior

| Impiden completar la migración | No impiden el DDL; pueden conciliarse después |
| --- | --- |
| Capacidad total de token nula/no positiva; usada nula, negativa o superior al total. | Viaje con más de 65 plazas comprometidas: se conservan derechos, se bloquean nuevas ventas y se permite emitir sobre asientos libres. |
| Tiquete con asiento, token o estado nulo; más de un tiquete no cancelado para el mismo asiento. | Cantidad positiva del plan distinta de la del lote; el compromiso se cuenta conservadoramente. |
| Dos planes vinculados al mismo token, incluidos planes cancelados. | Pares plan/lote sin vínculo confirmado, tokens pendientes y planes sin pagos: no se fusionan ni cancelan por inferencia. |
| Cantidad de asientos de plan nula/no positiva. | Diferencia entre contador de usos y tiquetes reales **si ambos contadores cumplen los checks**. El lote afectado puede seguir bloqueado para emisión hasta conciliar. |
| Números de asiento o bloqueos repetidos por viaje. | Estados de mapa incoherentes, capacidad del bus distinta del mapa o vínculos no nulos entre viajes distintos: requieren corrección puntual autorizada. |
| Nuevo índice del nombre esperado con definición/estado incorrectos; duplicados de referencias de pago si esas columnas ya existían. | Plan completado sin token, estados contradictorios y anomalías de pagos: no inventar pagos ni borrar historial. Algunas requieren intervención puntual fuera de las operaciones nuevas. |

También detienen la ventana permisos insuficientes, bloqueos/timeout SQL, respaldo no restaurable o falta de una barrera de tráfico efectiva. Que una inconsistencia no bloquee el DDL **no garantiza** que el registro afectado pueda operar: se mantiene el rechazo seguro donde corresponda. Ninguna inconsistencia histórica se corrige automáticamente por migrar.


## Actualización de estabilización posterior

Consultar `estabilizacion-sgtqr.md`: sustituye contratos anteriores donde difieran. Nuevas emisiones/pagos requieren `operacion_id`; cancelar viaje y modificar cantidad exigen motivo. La vinculación exige confirmación documental y cualquier emisión anticipada debe autorizarse explícitamente. La migración actual añade actor, excepción anticipada, reclamación de correo y protección RESTRICT frente a cascadas; se ensaya esa versión completa antes de publicar. No publicar hasta terminar el viaje operativo de reemplazo y recibir autorización nueva.

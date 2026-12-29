# Cierre local de issues #15–18

Solo preparación local. Las issues continúan abiertas. No se han realizado commits,
pushes, despliegues, migraciones de producción ni cambios de credenciales o datos reales.
Se conserva el parche previo de capacidad, reemisión, integridad, seguridad y publicación.

## #15 — Cancelar abonos completados

La solución ya estaba en el código local pendiente, aunque no necesariamente en GitHub.
Se conserva: el menú permite cancelar planes activos o completados, exige motivo y
confirmación y cancela el compromiso y su token en una transacción. Si existen tiquetes
vigentes o escaneados, rechaza la operación antes de modificar registros: el administrador
debe resolverlos expresamente. No hay cancelación masiva implícita ni devolución ficticia.

Los pagos, los tiquetes cancelados, los QR y la auditoría se mantienen. Al cancelar
definitivamente el plan sin tiquetes vigentes se libera su compromiso una sola vez;
repetir la solicitud no libera capacidad adicional. Se comprobó también que el token
cancelado no permite nuevos canjes. Sin esquema adicional específico de esta issue.

Se ajustó únicamente el comportamiento modal del menú de abonos en sus dos ubicaciones:
el menú no compite con los diálogos que abre. La prueba real detectó que esa superposición
podía dejar el panel oculto para tecnologías de asistencia después de cerrar el diálogo.

## #16 — Abonos registrados del mes

El código local estabilizado ya calculaba los ingresos a partir de `abono_movimientos`,
sin sumar tokens o tiquetes como si fueran cobros adicionales. El problema restante era
que incluía movimientos de viajes cancelados en el indicador operativo.

La tarjeta se llama **Abonos registrados** y suma importes efectivos de pagos cuya fecha
original pertenece al mes de Costa Rica y cuyo viaje no está cancelado. Los viajes ya
realizados que no se cancelaron también conservan sus cobros del mes. Los importes de
viajes cancelados se muestran aparte como contexto histórico excluido, sin presumir que
fueron devueltos. Cancelar un plan tampoco implica reembolsar sus pagos.

Los ajustes de #17 corrigen el importe vigente del pago en su fecha original; no se
registran como cobros o devoluciones del mes del ajuste. Se conservan los originales y
los ajustes para reconstruir el historial. El saldo pendiente usa los mismos importes
efectivos. Los montos proyectados se mantienen identificados como tales en abonos.

**Límite de datos:** no existe evidencia financiera independiente del cobro de cada compra
directa/token. Por eso no se infieren ingresos multiplicando tiquetes por precio ni se
atribuyen cobros entre viajes. La tarjeta aclara que no incluye cobros directos sin registro.
No es un estado contable de caja ni sustituye la conciliación de devoluciones reales.
Sin esquema adicional propio; consume la tabla de ajustes de #17 cuando corresponde.

## #17 — Corregir un pago registrado

Antes solo se podían añadir pagos; no existía un ajuste trazable del importe ya registrado.
Ahora ambos paneles de abonos ofrecen **Corregir pago registrado**, también para planes
completados y para registros históricos. Permite seleccionar el pago por ID, fecha e
importe, ver su original e historial, indicar importe correcto y motivo y confirmar que
se trata de un error de registro. Solo admin/superadmin; el actor lo obtiene el servidor.

Se añade `abono_correcciones`, con importes anterior/nuevo exactos de dos decimales,
motivo, actor, fecha, pago/plan y referencia idempotente. El movimiento original y su
fecha no se sobrescriben. Una FK compuesta impide asociar el ajuste a otro plan. No se
crean pagos negativos, reembolsos, compras nuevas ni movimientos entre viajes.

El servicio bloquea viaje, plan y registros asociados, comprueba el importe esperado y
calcula saldo/estado con los ajustes. Solicitudes repetidas devuelven el resultado sin
duplicarlo; una edición desactualizada se rechaza. Comparte los bloqueos con pago,
emisión y cancelación. Una falla revierte todo el ajuste y cualquier token nuevo.

- Si queda saldo y el token no tiene tiquetes vigentes ni uso inconsistente, el plan vuelve
  a activo, conserva el mismo token y la misma capacidad comprometida. Se bloquea el
  canje y se revoca cualquier autorización previa de emisión anticipada. Al completar el
  saldo vuelve a utilizar el mismo token.
- Si el ajuste dejaría saldo con tiquetes vigentes/escaneados o uso inconsistente, se
  bloquea todo con explicación administrativa. No se cancelan tiquetes ni se liberan cupos.
- Si un exceso histórico se corrige y el total sigue cubriendo el precio, conserva los
  tiquetes válidos y el token. No se permite un total efectivo negativo ni superior al precio.
- Un plan cancelado sigue cancelado. Una corrección de un viaje cerrado no reabre ventas
  ni crea un token para ese viaje. Los vínculos/estados históricos incompatibles requieren
  conciliación explícita; no se reparan por coincidencia de contactos.

**Decisión pendiente en casos concretos:** los ajustes bloqueados por tiquetes emitidos
requieren que el administrador acuerde y autorice una resolución comercial independiente.
No se ha creado una vía automática para invalidar derechos ya emitidos.

## #18 — Gracia administrativa de tres días

Los filtros comparaban directamente contra el instante de salida, causando desaparición
anticipada de los registros. Ahora tokens, abonos, tiquetes, historial de escaneo y listado
de viajes usan el mismo criterio de visibilidad administrativa, separado de los permisos
para vender, reservar o canjear.

- Con `viajes.fecha_finalizacion` real registrada: visible hasta ese instante + 72 horas.
- Sin finalización real: se usa únicamente como referencia de visibilidad el final del día
  de salida en **America/Costa_Rica**, más tres días completos. Ejemplo: salida el 27/12,
  visible hasta el 30/12 23:59:59; se oculta del listado predeterminado el 31/12 a las 00:00.
  Esto no afirma que el viaje haya terminado efectivamente ese día.
- El histórico sigue accesible mediante los controles existentes de histórico/pasados;
  no se borra información. Los cancelados requieren la vista histórica correspondiente.

Se añade `fecha_finalizacion timestamptz` nullable, sin rellenar fechas históricas ni
crear una nueva operación de finalización. Si ya existe con un tipo sin zona, la migración
se detiene para confirmar cómo interpretarlo. La fecha real tiene prioridad cuando existe.

La API mantiene bloqueadas ventas/reservas/canjes tras la salida, ante finalización real
registrada o cancelación. La gracia no amplía la ventana comercial ni habilita compras
desde los selectores de creación. Los escaneos de viajes realmente finalizados se rechazan.

## Pruebas y publicación

Resultado: **95 pruebas de backend aprobadas**, incluidas 19 específicas de estas issues,
y **3 ensayos integrales de navegador aprobados**. PostgreSQL efímero y datos sintéticos;
nunca se carga el `.env` del backend:

- Casos específicos #15–18: liberación idempotente, pagos conservados, token inválido,
  exclusión de cancelados, límites mensuales CR, ajustes encadenados, permisos, motivo,
  confirmación, importe esperado, concurrencia, rollback y precisión decimal.
- Ajuste que reabre un plan sin tiquetes y conserva su token/cupo; rechazo con tiquetes
  vigentes o escaneados; exceso histórico corregido sin alterar tiquetes; corrección de
  viaje cerrado sin crear derechos nuevos.
- Límites exactos de gracia SQL/Python, finalización real prioritaria, acceso histórico
  y rechazo de nuevas operaciones comerciales.
- Migración desde esquema legado, repetición con ajustes ya guardados y rollback ante
  zona horaria ambigua; regresiones de capacidad, reemisión y seguridad previas.
- Frontend compilado + API + PostgreSQL reales, sin mocks: Chromium escritorio, Pixel 7
  emulado y WebKit iPhone 13 emulado. Pago, corrección, recompletado con el mismo token,
  cancelación de plan completado, reserva, QR, reemisión, PDF, PNG y permisos.
- Pausa persistente de escrituras incluyendo `abono_correcciones`, backup/restore real en
  otra base, JWT sintético rotado, lecturas y reapertura controlada. Los datos y secuencias
  coinciden al restaurar. TypeScript y build aprobados.

La validación móvil es emulada; no sustituye una comprobación en dispositivos físicos.
Se conservan avisos de deprecación de dependencias preexistentes, sin fallos de pruebas.

La migración pendiente `001_unified_capacity.sql` integra la tabla, índices/FK y columna
nuevos; no se crea una segunda migración de producción ni se ejecuta DDL al arrancar.
`000_preflight_readonly.sql`, los cuatro scripts de pausa y el manifiesto incorporan
los cambios. El preflight diferencia importes originales de efectivos; sus avisos no
autorizan a eliminar registros ni a atribuir pagos a otras compras.

Procedimiento vigente: [publicacion-segura.md](publicacion-segura.md). La versión puede
pasar a revisión para publicación; siguen pendientes autorización expresa, permisos,
respaldo real restaurable, preflight del estado congelado, migración y despliegues
coordinados con pausa, y rotación JWT autorizada. Nada de esto se ejecutó en producción.

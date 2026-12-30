# Modelo 2x57

El identificador de distribución es exactamente `2x57`, con capacidad fija de
57 plazas. Se incorpora al catálogo de plantillas existente, sin tablas,
migraciones, semillas ni conversiones de unidades o viajes históricos.

## Distribución

Las primeras 13 filas son las estándar de dos plazas a cada lado del pasillo.
La referencia muestra las filas desde 17–20 hasta 49–52 con ese patrón; las
filas 1–16 siguen la misma secuencia estándar, sin excepciones de numeración.

```text
             FRENTE
  1   2       │       3   4
  5   6       │       7   8
  9  10       │      11  12
 13  14       │      15  16
 17  18       │      19  20
 21  22       │      23  24
 25  26       │      27  28
 29  30       │      31  32
 33  34       │      35  36
 37  38       │      39  40
 41  42       │      43  44
 45  46       │      47  48
 49  50       │      51  52
 53  54      57      55  56
```

Las cinco plazas traseras son botones independientes. El 57 cierra el pasillo.
La creación del viaje conserva los números reales `1`–`57` de los registros
`Asiento`; únicamente cambia su posición al renderizar la última fila.

## Integración y compatibilidad

- Registro de buses: opción `2x57`, capacidad 57 automática y validada también
  por API. La plantilla de una unidad existente no se convierte mediante edición.
- `buildSeatRows` se comparte entre mapa administrativo, selección pública y
  póster PNG. Las tres plantillas anteriores conservan su orden y presentación.
- El ajuste al ancho disponible y el espacio entre las cinco plazas traseras se
  aplican al nuevo modelo. Se conservan colores, tamaños base y acciones existentes.
- Capacidad, abonos, lotes, emisión y cancelación siguen los servicios
  transaccionales vigentes. Los PDF y reportes usan los números almacenados;
  no requieren una implementación específica.
- La imagen compartible conserva la selección explícita de datos públicos y la
  resolución fija de 1080 × 1920, independiente del tamaño o scroll de la pantalla.

## Validación local

- `backend/tests/test_bus_2x57.py`: creación y mapas, rechazo de otras capacidades,
  máximo de 57, abonos sin duplicar compromisos, cancelación/reemisión con historial,
  PDF y reporte de pasajeros. Usa PostgreSQL efímero de `conftest.py`.
- `frontend/tests/availability/bus-2x57.spec.ts`: geometría y selección individual,
  incluyendo ancho de 320 px, en escritorio, Android y WebKit/iPhone emulados.
- `frontend/tests/availability/share.spec.ts`: PNG completo, orden, posición central,
  colores, privacidad y descarga, con regresión de las plantillas anteriores.
- `frontend/tests/release/bus-2x57.spec.ts`: registro y creación desde formularios,
  emisión pública, recolocación, capacidad, PDF y PNG con HTTP y PostgreSQL reales
  del harness local existente `backend/tests/release_stack.py`, sin mocks de API.

Los ensayos de escritura no cargan `.env`, utilizan credenciales sintéticas y
una base aislada. La emulación de navegadores no sustituye la revisión final en
teléfonos físicos. La publicación y el registro de la unidad real requieren la
aprobación del administrador; esta implementación no los ejecuta.
Al publicar, actualizar backend y frontend antes de registrar la unidad real
o crear viajes con esta plantilla; usar la interfaz actualizada.

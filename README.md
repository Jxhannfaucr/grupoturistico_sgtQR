# Grupo Turístico - Sistema de Reservas y Emisión de Tiquetes

Sistema transaccional de alto rendimiento diseñado para la gestión de viajes, reserva atómica de asientos y emisión en tiempo real de pases de abordaje. Implementa bloqueos concurrentes (optimistic locking) para evitar sobreventa y colas de tareas en segundo plano para notificaciones por correo.

## 🚀 Arquitectura y Stack Tecnológico

El proyecto está dividido en dos microservicios principales contenerizados:

**Frontend (Client-Facing & Admin Panel)**
* **Framework:** Next.js (React)
* **Estilos:** Tailwind CSS + Shadcn UI
* **Iconografía:** Lucide React

**Backend (Core API & Generación de Documentos)**
* **Framework:** FastAPI (Python)
* **ORM & Base de Datos:** SQLAlchemy + PostgreSQL (Supabase)
* **Generación de PDFs:** xhtml2pdf + Jinja2 + qrcode (Generación en RAM para tiquetes y manifiestos, sin almacenamiento en disco)
* **Servicio de Correos:** Resend API (vía FastAPI BackgroundTasks)

## ⚙️ Características Principales

1. **Transacciones Atómicas:** Bloqueo temporal de asientos (5 minutos) ligado a `session_id`. Si la compra no finaliza, el asiento se libera automáticamente mediante limpieza pasiva.
2. **Validación de Capacidad de Lotes (Tokens):** El sistema calcula la `capacidad_restante` en tiempo real y rechaza solicitudes en el backend antes del procesamiento (Evita fraude en el cliente).
3. **Generación Dinámica de PDFs:** Los tiquetes y manifiestos de pasajeros se renderizan al vuelo inyectando hashes QR únicos y datos de la base de datos sobre plantillas HTML.
4. **Notificaciones Asíncronas:** El envío de correos con los PDFs adjuntos ocurre en un hilo separado (Background Tasks) para asegurar que el cliente reciba la confirmación en pantalla en milisegundos.
5. **Gestión de Abonos (Layaway):** Módulo paralelo de control financiero para pagos fraccionados. Registra el historial de pagos y genera el pase de abordar únicamente al completar el 100% del saldo.
6. **Centro de Control Logístico:** Vista administrativa con mapa de asientos interactivo que cruza la ocupación física con métricas financieras calculadas al vuelo (Ingreso Bruto, Lucro Cesante y Rendimiento % de ocupación).
7. **Gestión del Ciclo de Vida:** Interceptores y filtros a nivel ORM que bloquean transacciones y ocultan automáticamente la data de viajes finalizados o cancelados, manteniendo intacto el historial para futuras analíticas.

## Compartir disponibilidad de un viaje

En **Viajes → Control del viaje → Compartir disponibilidad** se abre una vista previa vertical con el logo, destino, fecha, ocupación y distribución del bus. **Descargar PNG** guarda la composición completa a 1080 × 1920 píxeles; **Abrir imagen** permite guardarla también desde Fotos en iPhone.

Al abrir la vista se consultan únicamente los dos GET administrativos existentes: detalle del viaje y mapa de asientos. La ocupación coincide con el mapa administrativo (tiquetes vigentes; no incluye bloqueos temporales de compra). El PNG conserva la fecha y hora de la consulta, pues la disponibilidad puede cambiar después. No se realizan consultas adicionales al exportar ni se incluyen datos personales, pagos o identificadores internos.

La generación usa Canvas 2D con dimensiones fijas, la tipografía Onest y el logo local. La vista previa y la descarga usan el mismo PNG. Las tres plantillas existentes comparten la misma función de distribución; un mapa incompleto impide la exportación.

### Validación local

Con el frontend iniciado en `http://localhost:3000`:

```sh
cd frontend
npm ci
npx playwright install chromium webkit
npm run test:availability
npx tsc --noEmit
```

Las pruebas usan datos simulados e interceptan todas las solicitudes `/api/`; no necesitan credenciales ni acceso a la base de datos. Cubren escritorio, móvil y WebKit con emulación de iPhone, numeración y colores de cada asiento, privacidad, dimensiones, descarga, errores y conservación de la vista administrativa. Los PNG de prueba quedan en `frontend/test-results/`, excluido de Git. La emulación no sustituye una comprobación en un iPhone físico.

Los archivos `.env`, `.env.*`, `*.env` y `.vercel/` se excluyen de Git; las plantillas `*.env.example` sin secretos se conservan. El backend exige `SECRET_KEY` desde el entorno. `backend/.dockerignore` evita copiar archivos de entorno a futuras imágenes Docker.

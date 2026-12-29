import logging
import uuid
from fastapi import Request
from fastapi.exceptions import RequestValidationError
from starlette.exceptions import HTTPException
from fastapi.responses import JSONResponse
from sqlalchemy.exc import IntegrityError, SQLAlchemyError

log = logging.getLogger("sgtqr.errors")


def install_error_handlers(app):
    if not any(isinstance(f, PrivateAccessFilter) for f in logging.getLogger("uvicorn.access").filters):
        logging.getLogger("uvicorn.access").addFilter(PrivateAccessFilter())
    async def internal(request: Request, exc: Exception):
        reference = uuid.uuid4().hex
        # No excepción completa, SQL, parámetros, cuerpo, QR ni URL con código de lote.
        log.error("request_failed reference=%s category=%s", reference, type(exc).__name__)
        return JSONResponse(status_code=500, content={"detail": "No se pudo completar la operación. Intenta de nuevo o contacta al administrador.", "referencia": reference})

    async def integrity(request: Request, exc: IntegrityError):
        constraint = getattr(getattr(exc.orig, "diag", None), "constraint_name", None)
        if constraint in {"tickets_asiento_vigente_key", "tickets_asiento_id_key", "asientos_bloqueados_viaje_numero_key", "asientos_bloqueados_viaje_id_numero_asiento_key"}:
            return JSONResponse(status_code=409, content={"detail": "Algún asiento ya no está disponible. Actualiza la selección e intenta de nuevo.", "codigo": "SEAT_UNAVAILABLE"})
        return await internal(request, exc)

    async def http(request: Request, exc: HTTPException):
        if exc.status_code >= 500: return await internal(request, exc)
        return JSONResponse(status_code=exc.status_code, content={"detail": exc.detail}, headers=exc.headers)

    async def validation(request: Request, exc: RequestValidationError):
        return JSONResponse(status_code=422, content={"detail": "Datos inválidos. Revisa la solicitud."})

    @app.middleware("http")
    async def safe_unhandled(request, call_next):
        try: return await call_next(request)
        except Exception as exc: return await internal(request, exc)

    app.add_exception_handler(IntegrityError, integrity)
    app.add_exception_handler(SQLAlchemyError, internal)
    app.add_exception_handler(HTTPException, http)
    app.add_exception_handler(RequestValidationError, validation)
    app.add_exception_handler(Exception, internal)


class PrivateAccessFilter(logging.Filter):
    def filter(self, record):
        if isinstance(record.args, tuple) and len(record.args) == 5:
            args = list(record.args)
            path = str(args[2]).split("?",1)[0]
            import re
            path = re.sub(r"(/api/(?:reservar|tokens/codigo)/)[^/]+", r"\1[redacted]", path)
            args[2] = path
            record.args = tuple(args)
        return True

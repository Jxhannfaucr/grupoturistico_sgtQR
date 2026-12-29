# app/routes/token.py
from fastapi import APIRouter, Depends, Query, status
from sqlalchemy.orm import Session
from typing import Optional

from app.database import get_db
from app.schemas.token import TokenCreate, TokenUpdate, TokenCompraCreate
from app.schemas.abono import CancelacionCompromiso
from app.services.token_service import (
    listar_tokens,
    obtener_token,
    obtener_token_por_codigo,
    crear_token,
    actualizar_token,
    eliminar_token,
    formatear_token,
)
from app.routes.auth import get_current_user, require_admin, require_operator

router = APIRouter(prefix="/tokens", tags=["tokens"])


@router.get("/")
def get_tokens(
    viaje_id: Optional[int] = Query(None, description="Filtrar por ID de viaje"),
    incluir_pasados: bool = Query(False, description="Mostrar tokens de viajes pasados/cancelados"),
    incluir_cancelados: bool = Query(False),
    db: Session = Depends(get_db),
    current_user: dict = Depends(require_admin),
):
    """Lista todos los lotes, filtrando por defecto los viajes ya finalizados."""
    tokens = listar_tokens(db, viaje_id=viaje_id, incluir_pasados=incluir_pasados, incluir_cancelados=incluir_cancelados)
    return [formatear_token(t) for t in tokens]


@router.post("/", status_code=status.HTTP_201_CREATED)
def post_token(
    data: TokenCreate,
    db: Session = Depends(get_db),
    current_user: dict = Depends(require_admin),
):
    """Crea un nuevo lote para un viaje con código autogenerado."""
    user_id = current_user.get("id") if isinstance(current_user, dict) else getattr(current_user, "id", None)
    token = crear_token(db, data, user_id=user_id)
    return {
        "message": "Lote creado exitosamente",
        "token": formatear_token(token),
    }


@router.post("/viaje/{viaje_id}/compra", status_code=status.HTTP_201_CREATED)
def post_token_compra(
    viaje_id: int,
    data: TokenCompraCreate,
    db: Session = Depends(get_db),
    current_user: dict = Depends(require_admin),
):
    """Genera un token de compra para un cliente en un viaje específico."""
    user_id = current_user.get("id") if isinstance(current_user, dict) else getattr(current_user, "id", None)
    
    token_data = TokenCreate(
        viaje_id=viaje_id,
        capacidad_total=1,
        cliente=data.cliente
    )
    
    token = crear_token(db, token_data, user_id=user_id)
    return {
        "message": "Token de compra creado exitosamente",
        "token": formatear_token(token),
    }


@router.get("/codigo/{codigo}")
def get_token_by_code(
    codigo: str,
    db: Session = Depends(get_db),
    current_user: dict = Depends(require_admin),
):
    """Busca un lote por su código único (útil para el escáner)."""
    token = obtener_token_por_codigo(db, codigo)
    return formatear_token(token)


@router.get("/{token_id}")
def get_token(
    token_id: int,
    db: Session = Depends(get_db),
    current_user: dict = Depends(require_admin),
):
    """Obtiene el detalle de un lote por ID."""
    token = obtener_token(db, token_id)
    return formatear_token(token)


@router.put("/{token_id}")
def put_token(
    token_id: int,
    data: TokenUpdate,
    db: Session = Depends(get_db),
    current_user: dict = Depends(require_admin),
):
    """Actualiza la capacidad de un lote existente."""
    token = actualizar_token(db, token_id, data)
    return {
        "message": "Lote actualizado exitosamente",
        "token": formatear_token(token),
    }


@router.delete("/{token_id}", status_code=status.HTTP_204_NO_CONTENT)
def delete_token(
    token_id: int,
    data: CancelacionCompromiso,
    db: Session = Depends(get_db),
    current_user: dict = Depends(require_admin),
):
    """Cancela el compromiso sin borrar el token ni su historial."""
    eliminar_token(db, token_id, data.motivo)
    return None

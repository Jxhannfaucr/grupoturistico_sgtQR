from app.routes.auth import require_admin
from fastapi import APIRouter, Depends, HTTPException, status
from sqlalchemy.orm import Session
from typing import List

from app.database import get_db
from app.schemas.usuario import UsuarioCreate, UsuarioUpdate, UsuarioOut
from app.services import usuario as svc

from app.models.usuarios import Usuario

router = APIRouter(dependencies=[Depends(require_admin)], prefix="/usuarios", tags=["Usuarios"])


@router.get("/", response_model=List[UsuarioOut])
def listar_usuarios(skip: int = 0, limit: int = 100, db: Session = Depends(get_db)):
    return svc.get_usuarios(db, skip=skip, limit=limit)


@router.get("/{usuario_id}", response_model=UsuarioOut)
def obtener_usuario(usuario_id: int, db: Session = Depends(get_db)):
    db_user = svc.get_usuario(db, usuario_id)
    if not db_user:
        raise HTTPException(status_code=404, detail="Usuario no encontrado")
    return db_user


@router.post("/", response_model=UsuarioOut, status_code=status.HTTP_201_CREATED)
def crear_usuario(data: UsuarioCreate, db: Session = Depends(get_db)):
    existente = svc.get_usuario_by_username(db, data.username)
    if existente:
        raise HTTPException(status_code=400, detail="El username ya está en uso")
    return svc.create_usuario(db, data)


@router.put("/{usuario_id}", response_model=UsuarioOut)
def actualizar_usuario(usuario_id: int, data: UsuarioUpdate, db: Session = Depends(get_db)):
    db_user = svc.update_usuario(db, usuario_id, data)
    if not db_user:
        raise HTTPException(status_code=404, detail="Usuario no encontrado")
    return db_user


@router.delete("/{usuario_id}", response_model=UsuarioOut)
def eliminar_usuario(usuario_id: int, db: Session = Depends(get_db)):
    usuario_a_borrar = db.query(Usuario).filter(Usuario.id == usuario_id).first()
    
    if not usuario_a_borrar:
        raise HTTPException(status_code=404, detail="Usuario no encontrado")

    usuario_data = UsuarioOut.from_orm(usuario_a_borrar)
    
    db_user = svc.delete_usuario(db, usuario_id)
    
    return usuario_data
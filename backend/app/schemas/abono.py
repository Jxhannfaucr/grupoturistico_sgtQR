from decimal import Decimal
# app/schemas/abono.py
from pydantic import BaseModel, Field, ConfigDict, field_validator
from typing import Optional


class AbonoPlanCreate(BaseModel):
    viaje_id: int = Field(..., description="ID del viaje al que pertenece el plan de abono")
    cliente_nombre: str = Field(..., min_length=2, max_length=100)
    telefono: Optional[str] = Field(None, max_length=30)
    cantidad_asientos_proyectados: int = Field(..., gt=0, description="Cantidad de asientos que cubrirá el plan")
    precio_total: float = Field(..., gt=0, allow_inf_nan=False, description="Precio total a pagar por el plan")


class AbonoMovimientoCreate(BaseModel):
    operacion_id: str = Field(..., min_length=16, max_length=80)
    monto: float = Field(..., gt=0, allow_inf_nan=False, description="Monto abonado en este pago")


class VinculoLote(BaseModel):
    titularidad_confirmada: bool = False
    autorizar_emision_anticipada: bool = False
    token_id: int = Field(..., gt=0)
    motivo: str = Field(..., min_length=10, max_length=500)


class CancelacionCompromiso(BaseModel):
    motivo: str = Field(..., min_length=10, max_length=500)


class AbonoCorreccionCreate(BaseModel):
    model_config = ConfigDict(extra="forbid")
    monto_anterior: Decimal = Field(..., ge=0, max_digits=16, decimal_places=2, allow_inf_nan=False)
    monto_nuevo: Decimal = Field(..., ge=0, max_digits=16, decimal_places=2, allow_inf_nan=False)
    motivo: str = Field(..., min_length=10, max_length=500)
    confirmado: bool = False
    operacion_id: str = Field(..., min_length=16, max_length=80)


    @field_validator("motivo")
    @classmethod
    def motivo_significativo(cls,value):
        value=value.strip()
        if len(value)<10: raise ValueError("Indica un motivo de al menos 10 caracteres.")
        return value

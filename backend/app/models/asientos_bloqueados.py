from sqlalchemy import Column, Integer, String, DateTime, ForeignKey, UniqueConstraint
from app.database import Base

class AsientoBloqueado(Base):
    __tablename__ = "asientos_bloqueados"
    __table_args__ = (UniqueConstraint("viaje_id", "numero_asiento", name="asientos_bloqueados_viaje_numero_key"),)

    id = Column(Integer, primary_key=True, index=True)
    viaje_id = Column(Integer, ForeignKey("viajes.id"), nullable=False)
    numero_asiento = Column(String, nullable=False)
    session_id = Column(String, nullable=False)
    expira_en = Column(DateTime(timezone=True), nullable=False)

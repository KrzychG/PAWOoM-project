from sqlalchemy import Column, Float, ForeignKey, Integer, String
from app.database import Base

class BikeRow(Base):
    __tablename__ = "bikes"
    
    id = Column(String(32), primary_key=True)
    model = Column(String(100), nullable=False)
    status = Column(String(20), default="free", nullable=False)


# tabela przetworzonych event_id do zachowania idempotentnosci po restarcie
class ProcessedEventRow(Base):
    __tablename__ = "processed_events"

    event_id = Column(String(64), primary_key=True)
    processed_at = Column(String(64), nullable=False)


class BikeEventRow(Base):
    __tablename__ = "bike_events"

    id = Column(Integer, primary_key=True, autoincrement=True)
    event_id = Column(String(64), unique=True, nullable=False)
    bike_id = Column(String(32), ForeignKey("bikes.id"), nullable=False)
    event_type = Column(String(64), nullable=False)
    transaction_id = Column(String(64), nullable=True)
    duration_minutes = Column(Integer, nullable=True)
    amount = Column(Float, nullable=True)
    occurred_at = Column(String(64), nullable=True)

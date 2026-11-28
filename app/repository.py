from datetime import datetime, timezone
from sqlalchemy.orm import sessionmaker
from app.db_models import BikeEventRow, BikeRow, ProcessedEventRow

class BikeRepository:
    def __init__(self, session_factory: sessionmaker):
        self.session_factory = session_factory

    def get_all(self):
        with self.session_factory() as session:
            rows = session.query(BikeRow).all()
            return [{"id": r.id, "model": r.model, "status": r.status} for r in rows]

    def get(self, bike_id: str):
        with self.session_factory() as session:
            row = session.query(BikeRow).filter(BikeRow.id == bike_id).first()
            if row:
                return {"id": row.id, "model": row.model, "status": row.status}
            return None

    def update_status(self, bike_id: str, new_status: str):
        with self.session_factory() as session:
            with session.begin(): 
                row = session.query(BikeRow).filter(BikeRow.id == bike_id).first()
                if not row:
                    raise LookupError(f"Rower {bike_id} nie istnieje.")
                if new_status == "rented" and row.status == "service":
                    raise ValueError("Nie można wypożyczyć roweru, który aktualnie znajduje się w naprawie (status: service).")
                if new_status == "rented" and row.status == "rented":
                    raise ValueError("Rower jest już obecnie wypożyczony.")
                    
                row.status = new_status
                result = {"id": row.id, "model": row.model, "status": row.status}
            return result

    def seed_initial_data(self):
        with self.session_factory() as session:
            with session.begin():
                if not session.query(BikeRow).filter(BikeRow.id == "BIKE-01").first():
                    session.add(BikeRow(id="BIKE-01", model="Veturilo Standard", status="free"))
                if not session.query(BikeRow).filter(BikeRow.id == "BIKE-02").first():
                    session.add(BikeRow(id="BIKE-02", model="Veturilo E-Bike", status="service"))

    def apply_ride_charged_event(self, event: dict) -> bool:
        event_id = str(event["event_id"])
        bike_id = str(event["bike_id"])
        with self.session_factory() as session:
            with session.begin():
                if session.get(ProcessedEventRow, event_id) is not None:
                    return False

                row = session.query(BikeRow).filter(BikeRow.id == bike_id).first()
                if not row:
                    raise LookupError(f"Rower {bike_id} nie istnieje.")

                session.add(
                    ProcessedEventRow(
                        event_id=event_id,
                        processed_at=datetime.now(timezone.utc).isoformat(),
                    )
                )
                session.add(
                    BikeEventRow(
                        event_id=event_id,
                        bike_id=bike_id,
                        event_type=str(event.get("event_type") or "RideCharged"),
                        transaction_id=event.get("transaction_id"),
                        duration_minutes=event.get("duration_minutes"),
                        amount=event.get("amount"),
                        occurred_at=event.get("occurred_at"),
                    )
                )
                # po rozliczeniu przejazdu wypozyczony rower wraca do stanu free
                if row.status == "rented":
                    row.status = "free"
            return True

    def get_bike_events(self, bike_id: str):
        with self.session_factory() as session:
            row = session.query(BikeRow).filter(BikeRow.id == bike_id).first()
            if not row:
                return None
            events = (
                session.query(BikeEventRow)
                .filter(BikeEventRow.bike_id == bike_id)
                .order_by(BikeEventRow.id)
                .all()
            )
            return {
                "bike_id": row.id,
                "status": row.status,
                "rides_count": len(events),
                "events": [
                    {
                        "event_id": ev.event_id,
                        "event_type": ev.event_type,
                        "transaction_id": ev.transaction_id,
                        "duration_minutes": ev.duration_minutes,
                        "amount": ev.amount,
                        "occurred_at": ev.occurred_at,
                    }
                    for ev in events
                ],
            }

    def count_processed_events(self) -> int:
        with self.session_factory() as session:
            return session.query(ProcessedEventRow).count()

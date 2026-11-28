from contextlib import asynccontextmanager
import logging
import os
from typing import Annotated, List

from fastapi import FastAPI, HTTPException, Path, Request, Response, status
from fastapi.responses import JSONResponse
from redis.exceptions import RedisError
from sqlalchemy import text
from sqlalchemy.exc import SQLAlchemyError

from app import db_models
from app.cache import JsonCache
from app.database import Base, make_database
from app.models import BikeSchema, UpdateStatusSchema
from app.repository import BikeRepository
from shared.eureka import build_eureka_client
from shared.messaging import BrokerUnavailableError, RabbitEventBroker

logger = logging.getLogger(__name__)
ALLOWED_STATUSES = ("free", "rented", "service")
QUEUE_NAME = "bike.payment-events"
ROUTING_KEY = "ride.charged"


def _build_redis_client():
    import redis
    from redis.backoff import NoBackoff
    from redis.retry import Retry

    common_kwargs = {
        "decode_responses": True,
        "socket_connect_timeout": 0.5,
        "socket_timeout": 0.5,
        "retry": Retry(NoBackoff(), 0),
    }

    redis_url = os.getenv("REDIS_URL")
    if redis_url:
        return redis.Redis.from_url(redis_url, **common_kwargs)

    redis_host = os.getenv("REDIS_HOST", "127.0.0.1")
    redis_port = int(os.getenv("REDIS_PORT", "6379"))
    return redis.Redis(host=redis_host, port=redis_port, **common_kwargs)


def create_app(database_url=None, redis_client=None, eureka_client=None, event_broker=None):
    client = (
        eureka_client
        if eureka_client is not None
        else build_eureka_client("BIKE-RENTAL-SERVICE", 8101)
    )
    broker = event_broker if event_broker is not None else RabbitEventBroker()

    @asynccontextmanager
    async def storage_lifespan(app: FastAPI):
        db_url = database_url or os.getenv("DATABASE_URL", "sqlite:///./app.db")
        engine, sessions = make_database(db_url)
        actual_client = None
        try:
            Base.metadata.create_all(engine)

            repo = BikeRepository(sessions)
            repo.seed_initial_data()

            actual_client = redis_client if redis_client is not None else _build_redis_client()
            prefix = os.getenv("CACHE_PREFIX", "lab2:bike-rental-service")
            ttl = int(os.getenv("CACHE_TTL_SECONDS", "60"))

            app.state.engine = engine
            app.state.repository = repo
            app.state.cache = JsonCache(
                actual_client,
                prefix=prefix,
                ttl=ttl,
                resource_name="bike",
            )
            app.state.redis = actual_client
            app.state.event_broker = broker

            # deklaracja kolejki przy starcie zeby nie gubic zdarzen wyslanych przed pierwszym odbiorem
            try:
                broker.bind_queue(QUEUE_NAME, ROUTING_KEY)
            except BrokerUnavailableError:
                logger.warning("RabbitMQ niedostepny przy starcie aplikacji")

            yield
        finally:
            try:
                broker.close()
            finally:
                try:
                    if actual_client is not None:
                        actual_client.close()
                finally:
                    engine.dispose()

    @asynccontextmanager
    async def lifespan(app: FastAPI):
        async with storage_lifespan(app):
            app.state.eureka_client = client
            try:
                await client.start()
                yield
            finally:
                await client.stop()

    app = FastAPI(title="Bike Rental Service", version="3.0.0", lifespan=lifespan)

    def handle_ride_charged(event: dict) -> None:
        event_id = str(event.get("event_id") or "")
        bike_id = str(event.get("bike_id") or "")
        if not event_id or not bike_id:
            raise ValueError("Brak wymaganego pola event_id lub bike_id")

        # zapis zdarzenia w bazie i usuniecie wpisu z cache dopiero po commicie
        applied = app.state.repository.apply_ride_charged_event(event)
        if applied:
            app.state.cache.delete(bike_id)

    @app.get("/health", status_code=status.HTTP_200_OK)
    def health_check():
        return {"status": "ok", "service": "bike-rental-service"}

    @app.get("/ready")
    def readiness(request: Request):
        try:
            with request.app.state.engine.connect() as connection:
                connection.execute(text("SELECT 1"))
            db_ok = True
        except SQLAlchemyError:
            db_ok = False

        try:
            cache_ok = bool(request.app.state.redis.ping())
        except (RedisError, RuntimeError, OSError):
            cache_ok = False

        readiness_status = "ok" if (db_ok and cache_ok) else ("degraded" if db_ok else "error")
        status_code = status.HTTP_200_OK if db_ok else status.HTTP_503_SERVICE_UNAVAILABLE

        return JSONResponse(
            status_code=status_code,
            content={
                "service": "bike-rental-service",
                "status": readiness_status,
                "database": "ok" if db_ok else "down",
                "cache": "ok" if cache_ok else "down",
            },
        )

    @app.get("/bikes", response_model=List[BikeSchema])
    def get_all_bikes(request: Request):
        return request.app.state.repository.get_all()

    @app.get("/bikes/{bike_id}", response_model=BikeSchema)
    def get_bike_by_id(
        bike_id: Annotated[str, Path(min_length=3, max_length=10, description="Identyfikator roweru")],
        request: Request,
        response: Response,
    ):
        cache = request.app.state.cache
        repo = request.app.state.repository

        cached, source = cache.get(bike_id)
        if cached is not None:
            logger.info("Cache %s for bike_id=%s", source, bike_id)
            response.headers["X-Cache"] = source
            return cached

        result = repo.get(bike_id)
        if result is None:
            raise HTTPException(
                status_code=status.HTTP_404_NOT_FOUND,
                detail="Nie znaleziono roweru o podanym ID.",
            )

        payload = BikeSchema.model_validate(result).model_dump(mode="json")
        if source != "BYPASS" and not cache.put(bike_id, payload):
            source = "BYPASS"

        logger.info("Cache %s for bike_id=%s", source, bike_id)
        response.headers["X-Cache"] = source
        return payload

    @app.patch("/bikes/{bike_id}/status", response_model=BikeSchema)
    def update_bike_status(
        bike_id: Annotated[str, Path(min_length=3, max_length=10, description="Identyfikator roweru")],
        payload: UpdateStatusSchema,
        request: Request,
    ):
        repo = request.app.state.repository
        cache = request.app.state.cache

        if payload.status not in ALLOWED_STATUSES:
            raise HTTPException(
                status_code=422,
                detail=f"Nieprawidłowy status. Dozwolone to: {list(ALLOWED_STATUSES)}",
            )

        try:
            updated = repo.update_status(bike_id, payload.status)
        except LookupError as exc:
            raise HTTPException(
                status_code=status.HTTP_404_NOT_FOUND,
                detail=str(exc),
            ) from exc
        except ValueError as exc:
            raise HTTPException(
                status_code=status.HTTP_409_CONFLICT,
                detail=str(exc),
            ) from exc

        if updated is None:
            raise HTTPException(
                status_code=status.HTTP_404_NOT_FOUND,
                detail="Nie znaleziono roweru o podanym ID.",
            )

        # Unieważnienie klucza po udanym zatwierdzeniu transakcji bazy danych
        cache.delete(bike_id)
        return BikeSchema.model_validate(updated)

    @app.get("/bikes/{bike_id}/events")
    def get_bike_events(
        bike_id: Annotated[str, Path(min_length=3, max_length=10, description="Identyfikator roweru")],
        request: Request,
    ):
        result = request.app.state.repository.get_bike_events(bike_id)
        if result is None:
            raise HTTPException(
                status_code=status.HTTP_404_NOT_FOUND,
                detail="Nie znaleziono roweru o podanym ID.",
            )
        return result

    @app.post("/bikes/consume-events")
    def consume_bike_events(request: Request):
        try:
            consumed = request.app.state.event_broker.consume_available(
                QUEUE_NAME, handle_ride_charged
            )
        except BrokerUnavailableError as exc:
            raise HTTPException(
                status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
                detail="Broker RabbitMQ jest niedostępny.",
            ) from exc
        except (ValueError, LookupError) as exc:
            raise HTTPException(
                status_code=422,
                detail=f"Nieprawidłowy ładunek zdarzenia: {exc}",
            ) from exc

        return {
            "queue": QUEUE_NAME,
            "consumed_messages": consumed,
            "unique_events_processed": request.app.state.repository.count_processed_events(),
        }

    return app


app = create_app()

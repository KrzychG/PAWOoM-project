from contextlib import asynccontextmanager
import os
from typing import Annotated, List
from urllib.error import HTTPError, URLError

from fastapi import FastAPI, HTTPException, Path, Query, Request, status

from payment_service.app.models import (
    ChargeRequestSchema,
    ChargeResponseSchema,
    QuoteSchema,
    TariffsSchema,
)
from shared.eureka import build_eureka_client

UNLOCK_FEE = 2.0
TARIFF_RATES = {
    "standard": 0.5,
    "ebike": 0.8,
}


def _calculate_cost(bike_model: str, duration_minutes: int) -> tuple[str, float, float]:
    normalized = bike_model.lower()
    tariff = "ebike" if ("e-bike" in normalized or "ebike" in normalized) else "standard"
    rate = TARIFF_RATES[tariff]
    total = round(UNLOCK_FEE + rate * duration_minutes, 2)
    return tariff, rate, total


async def _fetch_bike_details(eureka_client, bike_service_name: str, bike_id: str) -> dict:
    try:
        result = await eureka_client.do_service(
            bike_service_name,
            f"/bikes/{bike_id}",
            return_type="json",
            timeout=3,
        )
    except HTTPError as exc:
        if exc.code == status.HTTP_404_NOT_FOUND:
            raise HTTPException(
                status_code=status.HTTP_404_NOT_FOUND,
                detail=f"Nie znaleziono roweru {bike_id} w usłudze wypożyczalni.",
            ) from exc
        if exc.code == status.HTTP_422_UNPROCESSABLE_CONTENT:
            raise HTTPException(
                status_code=status.HTTP_422_UNPROCESSABLE_CONTENT,
                detail="Nieprawidłowy identyfikator roweru.",
            ) from exc
        raise HTTPException(
            status_code=status.HTTP_502_BAD_GATEWAY,
            detail="Zależna usługa wypożyczalni zwróciła błąd HTTP.",
        ) from exc
    except (URLError, TimeoutError) as exc:
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail="Zależna usługa wypożyczalni rowerów jest niedostępna.",
        ) from exc

    if not isinstance(result, dict) or "model" not in result or "id" not in result:
        raise HTTPException(
            status_code=status.HTTP_502_BAD_GATEWAY,
            detail="Nieprawidłowy format odpowiedzi z usługi wypożyczalni.",
        )
    return result


def create_app(eureka_client=None) -> FastAPI:
    client = (
        eureka_client
        if eureka_client is not None
        else build_eureka_client("PAYMENT-SERVICE", 8102)
    )
    bike_service_name = os.getenv("BIKE_SERVICE_NAME", "BIKE-RENTAL-SERVICE")

    @asynccontextmanager
    async def lifespan(app: FastAPI):
        app.state.eureka_client = client
        app.state.bike_service_name = bike_service_name
        app.state.transactions = []
        try:
            await client.start()
            yield
        finally:
            await client.stop()

    app = FastAPI(title="Payment Service", version="1.0.0", lifespan=lifespan)

    @app.get("/health", status_code=status.HTTP_200_OK)
    def health_check():
        return {"status": "ok", "service": "payment-service"}

    @app.get("/payments/tariffs", response_model=TariffsSchema)
    def get_tariffs():
        return {
            "currency": "PLN",
            "unlock_fee": UNLOCK_FEE,
            "rates_per_minute": dict(TARIFF_RATES),
        }

    @app.get("/payments/quote/{bike_id}", response_model=QuoteSchema)
    async def get_ride_quote(
        bike_id: Annotated[str, Path(min_length=3, max_length=10, description="Identyfikator roweru")],
        request: Request,
        duration_minutes: Annotated[int, Query(ge=1, le=1440, description="Czas przejazdu w minutach")] = 15,
    ):
        bike = await _fetch_bike_details(
            request.app.state.eureka_client,
            request.app.state.bike_service_name,
            bike_id,
        )
        tariff, rate, total = _calculate_cost(bike["model"], duration_minutes)
        return {
            "bike_id": bike["id"],
            "bike_model": bike["model"],
            "bike_status": bike.get("status", "unknown"),
            "tariff": tariff,
            "duration_minutes": duration_minutes,
            "unlock_fee": UNLOCK_FEE,
            "rate_per_minute": rate,
            "estimated_cost": total,
            "currency": "PLN",
        }

    @app.post(
        "/payments/charge",
        response_model=ChargeResponseSchema,
        status_code=status.HTTP_201_CREATED,
    )
    async def charge_ride(payload: ChargeRequestSchema, request: Request):
        bike = await _fetch_bike_details(
            request.app.state.eureka_client,
            request.app.state.bike_service_name,
            payload.bike_id,
        )
        tariff, _, amount = _calculate_cost(bike["model"], payload.duration_minutes)
        tx_number = len(request.app.state.transactions) + 1
        transaction = {
            "transaction_id": f"tx_{tx_number:04d}",
            "user_id": payload.user_id,
            "bike_id": bike["id"],
            "bike_model": bike["model"],
            "duration_minutes": payload.duration_minutes,
            "tariff": tariff,
            "amount": amount,
            "currency": "PLN",
            "status": "completed",
        }
        request.app.state.transactions.append(transaction)
        return transaction

    @app.get("/payments/transactions", response_model=List[ChargeResponseSchema])
    def get_transactions(request: Request):
        return list(request.app.state.transactions)

    return app


app = create_app()

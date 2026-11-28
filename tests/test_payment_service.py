from urllib.error import HTTPError, URLError

from fastapi.testclient import TestClient
from httpx import ASGITransport, AsyncClient
import pytest

from app.cache import MemoryRedis
from app.main import create_app as create_bike_app
from payment_service.app.main import create_app as create_payment_app


@pytest.mark.anyio
async def test_payment_health_and_tariffs(fake_eureka_factory, fake_broker_factory):
    fake = fake_eureka_factory()
    app = create_payment_app(eureka_client=fake, event_broker=fake_broker_factory())

    async with app.router.lifespan_context(app):
        async with AsyncClient(
            transport=ASGITransport(app=app), base_url="http://test"
        ) as client:
            health = await client.get("/health")
            tariffs = await client.get("/payments/tariffs")

    assert health.status_code == 200
    assert health.json() == {"status": "ok", "service": "payment-service"}
    assert tariffs.status_code == 200
    assert tariffs.json() == {
        "currency": "PLN",
        "unlock_fee": 2.0,
        "rates_per_minute": {"standard": 0.5, "ebike": 0.8},
    }


@pytest.mark.anyio
async def test_quote_uses_service_discovery_and_lifespan(fake_eureka_factory, fake_broker_factory):
    fake = fake_eureka_factory(
        response={"id": "BIKE-01", "model": "Veturilo Standard", "status": "free"}
    )
    app = create_payment_app(eureka_client=fake, event_broker=fake_broker_factory())

    async with app.router.lifespan_context(app):
        assert fake.started is True
        assert fake.stopped is False
        async with AsyncClient(
            transport=ASGITransport(app=app), base_url="http://test"
        ) as client:
            response = await client.get("/payments/quote/BIKE-01?duration_minutes=20")

    assert fake.stopped is True
    assert response.status_code == 200
    assert response.json() == {
        "bike_id": "BIKE-01",
        "bike_model": "Veturilo Standard",
        "bike_status": "free",
        "tariff": "standard",
        "duration_minutes": 20,
        "unlock_fee": 2.0,
        "rate_per_minute": 0.5,
        "estimated_cost": 12.0,
        "currency": "PLN",
    }
    assert fake.calls == [
        ("BIKE-RENTAL-SERVICE", "/bikes/BIKE-01", "json", 3)
    ]


@pytest.mark.anyio
async def test_quote_ebike_tariff(fake_eureka_factory, fake_broker_factory):
    fake = fake_eureka_factory(
        response={"id": "BIKE-02", "model": "Veturilo E-Bike", "status": "service"}
    )
    app = create_payment_app(eureka_client=fake, event_broker=fake_broker_factory())

    async with app.router.lifespan_context(app):
        async with AsyncClient(
            transport=ASGITransport(app=app), base_url="http://test"
        ) as client:
            response = await client.get("/payments/quote/BIKE-02?duration_minutes=10")

    assert response.status_code == 200
    body = response.json()
    assert body["tariff"] == "ebike"
    assert body["rate_per_minute"] == 0.8
    assert body["estimated_cost"] == 10.0


@pytest.mark.anyio
async def test_quote_maps_404_from_bike_service(fake_eureka_factory, fake_broker_factory):
    fake = fake_eureka_factory(
        error=HTTPError("http://127.0.0.1:8101/bikes/UNKNOWN", 404, "Not Found", None, None)
    )
    app = create_payment_app(eureka_client=fake, event_broker=fake_broker_factory())

    async with app.router.lifespan_context(app):
        async with AsyncClient(
            transport=ASGITransport(app=app), base_url="http://test"
        ) as client:
            response = await client.get("/payments/quote/UNKNOWN")

    assert response.status_code == 404
    assert "detail" in response.json()


@pytest.mark.anyio
async def test_quote_maps_502_on_upstream_http_error(fake_eureka_factory, fake_broker_factory):
    fake = fake_eureka_factory(
        error=HTTPError("http://127.0.0.1:8101/bikes/BIKE-01", 500, "Server Error", None, None)
    )
    app = create_payment_app(eureka_client=fake, event_broker=fake_broker_factory())

    async with app.router.lifespan_context(app):
        async with AsyncClient(
            transport=ASGITransport(app=app), base_url="http://test"
        ) as client:
            response = await client.get("/payments/quote/BIKE-01")

    assert response.status_code == 502
    assert "detail" in response.json()


@pytest.mark.anyio
@pytest.mark.parametrize(
    "upstream_error",
    [URLError("Connection refused"), TimeoutError("Timed out")],
)
async def test_quote_maps_503_on_discovery_or_connection_error(
    fake_eureka_factory, fake_broker_factory, upstream_error
):
    fake = fake_eureka_factory(error=upstream_error)
    app = create_payment_app(eureka_client=fake, event_broker=fake_broker_factory())

    async with app.router.lifespan_context(app):
        async with AsyncClient(
            transport=ASGITransport(app=app), base_url="http://test"
        ) as client:
            response = await client.get("/payments/quote/BIKE-01")
            health = await client.get("/health")

    assert response.status_code == 503
    assert "detail" in response.json()
    assert health.status_code == 200


@pytest.mark.anyio
async def test_charge_uses_service_discovery_and_records_transaction(
    fake_eureka_factory, fake_broker_factory
):
    fake = fake_eureka_factory(
        response={"id": "BIKE-01", "model": "Veturilo Standard", "status": "rented"}
    )
    app = create_payment_app(eureka_client=fake, event_broker=fake_broker_factory())

    async with app.router.lifespan_context(app):
        async with AsyncClient(
            transport=ASGITransport(app=app), base_url="http://test"
        ) as client:
            charge_res = await client.post(
                "/payments/charge",
                json={"user_id": "usr_99", "bike_id": "BIKE-01", "duration_minutes": 45},
            )
            tx_res = await client.get("/payments/transactions")

    assert charge_res.status_code == 201
    assert charge_res.json() == {
        "transaction_id": "tx_0001",
        "user_id": "usr_99",
        "bike_id": "BIKE-01",
        "bike_model": "Veturilo Standard",
        "duration_minutes": 45,
        "tariff": "standard",
        "amount": 24.5,
        "currency": "PLN",
        "status": "completed",
    }
    assert tx_res.status_code == 200
    assert len(tx_res.json()) == 1
    assert fake.calls == [
        ("BIKE-RENTAL-SERVICE", "/bikes/BIKE-01", "json", 3)
    ]


def test_bike_rental_service_starts_and_stops_eureka_client(
    tmp_path, monkeypatch, fake_eureka_factory, fake_broker_factory
):
    monkeypatch.setenv("CACHE_PREFIX", "lab3:test:bike-rental-service")
    db_url = f"sqlite:///{(tmp_path / 'test_eureka_bike.db').as_posix()}"
    fake = fake_eureka_factory()
    app = create_bike_app(
        database_url=db_url,
        redis_client=MemoryRedis(),
        eureka_client=fake,
        event_broker=fake_broker_factory(),
    )

    with TestClient(app) as client:
        assert fake.started is True
        assert fake.stopped is False
        res = client.get("/health")
        assert res.status_code == 200

    assert fake.stopped is True

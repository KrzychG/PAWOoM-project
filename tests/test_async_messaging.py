from types import SimpleNamespace
from urllib.error import HTTPError

from fastapi.testclient import TestClient
import pytest

from app.cache import MemoryRedis
from app.main import create_app as create_bike_app
from payment_service.app.main import create_app as create_payment_app
from shared.messaging import InMemoryEventBroker, RabbitEventBroker


# oplata wysyla zdarzenie a usluga rowerowa aktualizuje stan i czysci cache
def test_charge_publishes_ride_charged_and_bike_service_consumes_and_invalidates_cache(
    tmp_path, monkeypatch, fake_eureka_factory
):
    monkeypatch.setenv("CACHE_PREFIX", "lab5:test:bike-rental-service")
    db_url = f"sqlite:///{(tmp_path / 'async_flow.db').as_posix()}"
    fake_redis = MemoryRedis()
    broker = InMemoryEventBroker()

    bike_app = create_bike_app(
        database_url=db_url,
        redis_client=fake_redis,
        eureka_client=fake_eureka_factory(),
        event_broker=broker,
    )
    payment_app = create_payment_app(
        eureka_client=fake_eureka_factory(
            response={"id": "BIKE-01", "model": "Veturilo Standard", "status": "rented"}
        ),
        event_broker=broker,
    )

    with TestClient(bike_app) as bike_client, TestClient(payment_app) as payment_client:
        rent_res = bike_client.patch("/bikes/BIKE-01/status", json={"status": "rented"})
        assert rent_res.status_code == 200

        warm_miss = bike_client.get("/bikes/BIKE-01")
        warm_hit = bike_client.get("/bikes/BIKE-01")
        assert warm_miss.headers.get("X-Cache") == "MISS"
        assert warm_hit.headers.get("X-Cache") == "HIT"
        assert warm_hit.json()["status"] == "rented"

        charge_res = payment_client.post(
            "/payments/charge",
            json={"user_id": "usr_1", "bike_id": "BIKE-01", "duration_minutes": 10},
        )
        assert charge_res.status_code == 201
        charge_body = charge_res.json()

        assert len(broker.published) == 1
        routing_key, event = broker.published[0]
        assert routing_key == "ride.charged"
        assert event["event_type"] == "RideCharged"
        assert event["bike_id"] == "BIKE-01"
        assert event["transaction_id"] == charge_body["transaction_id"]
        assert event["amount"] == 7.0
        assert "event_id" in event
        assert "occurred_at" in event

        before_consume = bike_client.get("/bikes/BIKE-01")
        assert before_consume.headers.get("X-Cache") == "HIT"
        assert before_consume.json()["status"] == "rented"

        consume_res = bike_client.post("/bikes/consume-events")
        assert consume_res.status_code == 200
        assert consume_res.json() == {
            "queue": "bike.payment-events",
            "consumed_messages": 1,
            "unique_events_processed": 1,
        }

        after_miss = bike_client.get("/bikes/BIKE-01")
        assert after_miss.status_code == 200
        assert after_miss.headers.get("X-Cache") == "MISS"
        assert after_miss.json()["status"] == "free"

        after_hit = bike_client.get("/bikes/BIKE-01")
        assert after_hit.headers.get("X-Cache") == "HIT"

        events_res = bike_client.get("/bikes/BIKE-01/events")
        assert events_res.status_code == 200
        events_body = events_res.json()
        assert events_body["bike_id"] == "BIKE-01"
        assert events_body["status"] == "free"
        assert events_body["rides_count"] == 1
        assert len(events_body["events"]) == 1
        assert events_body["events"][0]["event_id"] == event["event_id"]
        assert events_body["events"][0]["transaction_id"] == charge_body["transaction_id"]
        assert events_body["events"][0]["duration_minutes"] == 10
        assert events_body["events"][0]["amount"] == 7.0


# podwojna dostawa tego samego event_id nawet po restarcie jest idempotentna
def test_consumer_is_idempotent_for_duplicate_event_id_across_restarts(
    tmp_path, monkeypatch, fake_eureka_factory
):
    monkeypatch.setenv("CACHE_PREFIX", "lab5:test:idempotency")
    db_url = f"sqlite:///{(tmp_path / 'idempotency.db').as_posix()}"
    broker = InMemoryEventBroker()

    duplicate_event = {
        "event_id": "evt_dup_01",
        "event_type": "RideCharged",
        "transaction_id": "tx_0001",
        "bike_id": "BIKE-01",
        "duration_minutes": 12,
        "amount": 8.0,
        "occurred_at": "2026-12-08T00:00:00+00:00",
    }

    app1 = create_bike_app(
        database_url=db_url,
        redis_client=MemoryRedis(),
        eureka_client=fake_eureka_factory(),
        event_broker=broker,
    )
    with TestClient(app1) as client1:
        assert client1.patch("/bikes/BIKE-01/status", json={"status": "rented"}).status_code == 200
        broker.publish("ride.charged", dict(duplicate_event))
        broker.publish("ride.charged", dict(duplicate_event))

        res1 = client1.post("/bikes/consume-events")
        assert res1.status_code == 200
        assert res1.json()["consumed_messages"] == 2
        assert res1.json()["unique_events_processed"] == 1

        history1 = client1.get("/bikes/BIKE-01/events")
        assert history1.status_code == 200
        assert history1.json()["rides_count"] == 1
        assert history1.json()["status"] == "free"

    app2 = create_bike_app(
        database_url=db_url,
        redis_client=MemoryRedis(),
        eureka_client=fake_eureka_factory(),
        event_broker=broker,
    )
    with TestClient(app2) as client2:
        broker.publish("ride.charged", dict(duplicate_event))
        res2 = client2.post("/bikes/consume-events")
        assert res2.status_code == 200
        assert res2.json()["consumed_messages"] == 1
        assert res2.json()["unique_events_processed"] == 1

        history2 = client2.get("/bikes/BIKE-01/events")
        assert history2.status_code == 200
        assert history2.json()["rides_count"] == 1
        assert len(history2.json()["events"]) == 1


# nieznane pola w komunikacie nie psuja konsumenta
def test_consumer_ignores_unknown_fields_tolerant_reader(
    tmp_path, monkeypatch, fake_eureka_factory
):
    monkeypatch.setenv("CACHE_PREFIX", "lab5:test:tolerant")
    db_url = f"sqlite:///{(tmp_path / 'tolerant.db').as_posix()}"
    broker = InMemoryEventBroker()

    app = create_bike_app(
        database_url=db_url,
        redis_client=MemoryRedis(),
        eureka_client=fake_eureka_factory(),
        event_broker=broker,
    )
    with TestClient(app) as client:
        assert client.patch("/bikes/BIKE-01/status", json={"status": "rented"}).status_code == 200
        broker.publish(
            "ride.charged",
            {
                "event_id": "evt_extra_fields",
                "event_type": "RideCharged",
                "transaction_id": "tx_0099",
                "bike_id": "BIKE-01",
                "duration_minutes": 8,
                "amount": 6.0,
                "occurred_at": "2026-12-08T00:05:00+00:00",
                "promo_code": "SPRING",
                "nested_meta": {"source": "mobile"},
            },
        )
        res = client.post("/bikes/consume-events")
        assert res.status_code == 200
        assert res.json()["consumed_messages"] == 1
        assert res.json()["unique_events_processed"] == 1

        events_res = client.get("/bikes/BIKE-01/events")
        assert events_res.status_code == 200
        assert events_res.json()["status"] == "free"
        assert events_res.json()["rides_count"] == 1


# bledy walidacji lub biznesowe nie publikuja zadnego zdarzenia
def test_validation_conflict_or_missing_bike_does_not_publish_event(fake_eureka_factory):
    broker_422 = InMemoryEventBroker()
    app_422 = create_payment_app(
        eureka_client=fake_eureka_factory(),
        event_broker=broker_422,
    )
    with TestClient(app_422) as client:
        res_422 = client.post(
            "/payments/charge",
            json={"user_id": "usr_1", "bike_id": "BIKE-01", "duration_minutes": 0},
        )
        assert res_422.status_code == 422
        assert broker_422.published == []
        assert client.get("/payments/transactions").json() == []

    broker_409 = InMemoryEventBroker()
    app_409 = create_payment_app(
        eureka_client=fake_eureka_factory(
            response={"id": "BIKE-02", "model": "Veturilo E-Bike", "status": "service"}
        ),
        event_broker=broker_409,
    )
    with TestClient(app_409) as client:
        res_409 = client.post(
            "/payments/charge",
            json={"user_id": "usr_1", "bike_id": "BIKE-02", "duration_minutes": 15},
        )
        assert res_409.status_code == 409
        assert broker_409.published == []
        assert client.get("/payments/transactions").json() == []

    broker_404 = InMemoryEventBroker()
    app_404 = create_payment_app(
        eureka_client=fake_eureka_factory(
            error=HTTPError(
                "http://127.0.0.1:8101/bikes/UNKNOWN", 404, "Not Found", None, None
            )
        ),
        event_broker=broker_404,
    )
    with TestClient(app_404) as client:
        res_404 = client.post(
            "/payments/charge",
            json={"user_id": "usr_1", "bike_id": "UNKNOWN", "duration_minutes": 15},
        )
        assert res_404.status_code == 404
        assert broker_404.published == []
        assert client.get("/payments/transactions").json() == []


# brak brokera zwraca 503 bez zapisu transakcji
def test_broker_outage_returns_503_without_recording_transaction(
    tmp_path, monkeypatch, fake_eureka_factory
):
    monkeypatch.setenv("CACHE_PREFIX", "lab5:test:outage")
    down_broker = InMemoryEventBroker(down=True)

    payment_app = create_payment_app(
        eureka_client=fake_eureka_factory(
            response={"id": "BIKE-01", "model": "Veturilo Standard", "status": "rented"}
        ),
        event_broker=down_broker,
    )
    with TestClient(payment_app) as payment_client:
        charge_res = payment_client.post(
            "/payments/charge",
            json={"user_id": "usr_1", "bike_id": "BIKE-01", "duration_minutes": 15},
        )
        assert charge_res.status_code == 503
        assert payment_client.get("/payments/transactions").json() == []
        assert down_broker.published == []

    db_url = f"sqlite:///{(tmp_path / 'outage.db').as_posix()}"
    bike_app = create_bike_app(
        database_url=db_url,
        redis_client=MemoryRedis(),
        eureka_client=fake_eureka_factory(),
        event_broker=down_broker,
    )
    with TestClient(bike_app) as bike_client:
        assert bike_client.get("/health").status_code == 200
        consume_res = bike_client.post("/bikes/consume-events")
        assert consume_res.status_code == 503


# bledny ladunek bez bike_id zwraca 422 i zostawia wiadomosc w kolejce
def test_invalid_event_payload_returns_422_and_preserves_message(
    tmp_path, monkeypatch, fake_eureka_factory
):
    monkeypatch.setenv("CACHE_PREFIX", "lab5:test:invalid-payload")
    db_url = f"sqlite:///{(tmp_path / 'invalid_payload.db').as_posix()}"
    broker = InMemoryEventBroker()

    bike_app = create_bike_app(
        database_url=db_url,
        redis_client=MemoryRedis(),
        eureka_client=fake_eureka_factory(),
        event_broker=broker,
    )
    with TestClient(bike_app) as bike_client:
        broker.publish(
            "ride.charged",
            {"event_id": "evt_missing_bike", "event_type": "RideCharged"},
        )
        res = bike_client.post("/bikes/consume-events")
        assert res.status_code == 422
        assert len(broker._queues["bike.payment-events"]) == 1
        assert bike_client.get("/bikes/BIKE-01/events").json()["rides_count"] == 0


# RabbitEventBroker przy blednym ladunku robi nack i nie zamienia ValueError w BrokerUnavailableError
def test_rabbit_broker_nacks_and_preserves_payload_errors():
    class FakeChannel:
        def __init__(self):
            self.nacked = []
            self.acked = []

        def exchange_declare(self, **kwargs):
            pass

        def queue_declare(self, **kwargs):
            pass

        def basic_get(self, queue, auto_ack=False):
            return SimpleNamespace(delivery_tag=42), None, b'{"event_id": "evt_bad"}'

        def basic_nack(self, delivery_tag, requeue=True):
            self.nacked.append((delivery_tag, requeue))

        def basic_ack(self, delivery_tag):
            self.acked.append(delivery_tag)

    class FakeConnection:
        def __init__(self, channel):
            self._channel = channel
            self.is_open = True

        def channel(self):
            return self._channel

        def close(self):
            self.is_open = False

    fake_channel = FakeChannel()
    fake_connection = FakeConnection(fake_channel)
    broker = RabbitEventBroker(amqp_url="amqp://unused")
    broker._open_connection = lambda: fake_connection

    def reject_missing_bike(event):
        if not event.get("bike_id"):
            raise ValueError("Missing bike_id")

    with pytest.raises(ValueError, match="Missing bike_id"):
        broker.consume_available("bike.payment-events", reject_missing_bike)

    assert fake_channel.nacked == [(42, True)]
    assert fake_channel.acked == []
    assert fake_connection.is_open is False

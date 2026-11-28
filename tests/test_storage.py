import pytest
from fastapi.testclient import TestClient
from sqlalchemy.exc import SQLAlchemyError

from app.cache import MemoryRedis
from app.main import create_app
from shared.messaging import InMemoryEventBroker


@pytest.fixture
def setup_env(tmp_path, monkeypatch, fake_eureka_factory):
    monkeypatch.setenv("CACHE_PREFIX", "lab2:test:bike-rental-service")
    monkeypatch.setenv("CACHE_TTL_SECONDS", "45")
    db_url = f"sqlite:///{(tmp_path / 'test_bike.db').as_posix()}"
    fake_redis = MemoryRedis()
    return db_url, fake_redis, fake_eureka_factory


# trwałość zapisu w bazie SQLite po restarcie instancji aplikacji z pustym cache
def test_persistence_across_app_restarts(setup_env):
    db_url, fake_redis, eureka_factory = setup_env

    app1 = create_app(
        database_url=db_url,
        redis_client=fake_redis,
        eureka_client=eureka_factory(),
        event_broker=InMemoryEventBroker(),
    )
    with TestClient(app1) as client1:
        response = client1.patch("/bikes/BIKE-01/status", json={"status": "rented"})
        assert response.status_code == 200
        assert response.json()["status"] == "rented"

    # start nowej instancji aplikacji na tej samej bazie i z pustym cache
    app2 = create_app(
        database_url=db_url,
        redis_client=MemoryRedis(),
        eureka_client=eureka_factory(),
        event_broker=InMemoryEventBroker(),
    )
    with TestClient(app2) as client2:
        response = client2.get("/bikes/BIKE-01")
        assert response.status_code == 200
        assert response.headers.get("X-Cache") == "MISS"
        assert response.json()["status"] == "rented"

        list_response = client2.get("/bikes")
        assert list_response.status_code == 200
        statuses = {item["id"]: item["status"] for item in list_response.json()}
        assert statuses == {"BIKE-01": "rented", "BIKE-02": "service"}


# Scenariusz MISS -> HIT przy HIT repozytorium nie jest wywołane + weryfikacja klucza i TTL
def test_cache_aside_miss_then_hit(setup_env, monkeypatch):
    db_url, fake_redis, eureka_factory = setup_env
    app = create_app(
        database_url=db_url,
        redis_client=fake_redis,
        eureka_client=eureka_factory(),
        event_broker=InMemoryEventBroker(),
    )

    with TestClient(app) as client:
        original_get = app.state.repository.get
        calls = 0

        def counting_get(bike_id: str):
            nonlocal calls
            calls += 1
            return original_get(bike_id)

        monkeypatch.setattr(app.state.repository, "get", counting_get)

        # pierwszy odczyt z bazy MISS
        r1 = client.get("/bikes/BIKE-01")
        assert r1.status_code == 200
        assert r1.headers.get("X-Cache") == "MISS"
        assert r1.json()["id"] == "BIKE-01"

        expected_key = "lab2:test:bike-rental-service:bike:BIKE-01"
        assert expected_key in fake_redis.storage
        assert fake_redis.ttls[expected_key] == 45

        # drugi odczyt z cache HIT bez odwołania do repozytorium
        r2 = client.get("/bikes/BIKE-01")
        assert r2.status_code == 200
        assert r2.headers.get("X-Cache") == "HIT"
        assert r2.json() == r1.json()
        assert calls == 1


# unieważnianie pamięci podręcznej po modyfikacji danych
def test_cache_invalidation_after_update(setup_env):
    db_url, fake_redis, eureka_factory = setup_env
    app = create_app(
        database_url=db_url,
        redis_client=fake_redis,
        eureka_client=eureka_factory(),
        event_broker=InMemoryEventBroker(),
    )

    with TestClient(app) as client:
        client.get("/bikes/BIKE-01")
        r_hit = client.get("/bikes/BIKE-01")
        assert r_hit.headers.get("X-Cache") == "HIT"

        # zmiana stanu roweru zatwierdza bazę i usuwa klucz z cache
        patch_res = client.patch("/bikes/BIKE-01/status", json={"status": "rented"})
        assert patch_res.status_code == 200
        assert "lab2:test:bike-rental-service:bike:BIKE-01" not in fake_redis.storage

        r3 = client.get("/bikes/BIKE-01")
        assert r3.status_code == 200
        assert r3.headers.get("X-Cache") == "MISS"
        assert r3.json()["status"] == "rented"

        r4 = client.get("/bikes/BIKE-01")
        assert r4.status_code == 200
        assert r4.headers.get("X-Cache") == "HIT"
        assert r4.json()["status"] == "rented"


# obsługa awarii cache odporność odczytu i zapisu na niedostępny Redis BYPASS
def test_cache_failure_handling_bypass(setup_env):
    db_url, fake_redis, eureka_factory = setup_env
    app = create_app(
        database_url=db_url,
        redis_client=fake_redis,
        eureka_client=eureka_factory(),
        event_broker=InMemoryEventBroker(),
    )

    with TestClient(app) as client:
        fake_redis.down = True  # symulacja niedostępności Redis

        #odczyt nadal działa z bazy
        response = client.get("/bikes/BIKE-01")
        assert response.status_code == 200
        assert response.headers.get("X-Cache") == "BYPASS"

        # zapis do bazy danych musi się powieść mimo braku Redis
        patch_res = client.patch("/bikes/BIKE-01/status", json={"status": "rented"})
        assert patch_res.status_code == 200
        assert patch_res.json()["status"] == "rented"

        # kolejny odczyt potwierdza trwały zapis w bazie mimo nadal niedostępnego Redis
        after_patch = client.get("/bikes/BIKE-01")
        assert after_patch.status_code == 200
        assert after_patch.headers.get("X-Cache") == "BYPASS"
        assert after_patch.json()["status"] == "rented"


# ograniczenie spójności nieaktualny wpis w cache po awarii unieważnienia aż do TTL
def test_stale_cache_after_failed_invalidation(setup_env):
    db_url, fake_redis, eureka_factory = setup_env
    app1 = create_app(
        database_url=db_url,
        redis_client=fake_redis,
        eureka_client=eureka_factory(),
        event_broker=InMemoryEventBroker(),
    )

    with TestClient(app1) as client:
        # wypełnienie cache wartością początkową free
        r1 = client.get("/bikes/BIKE-01")
        assert r1.status_code == 200
        assert r1.headers.get("X-Cache") == "MISS"
        assert r1.json()["status"] == "free"

        # chwilowa awaria Redis podczas zapisu commit w SQLite udaje się, DEL zawodzi
        fake_redis.down = True
        patch_res = client.patch("/bikes/BIKE-01/status", json={"status": "rented"})
        assert patch_res.status_code == 200
        assert patch_res.json()["status"] == "rented"

        # po powrocie Redis stary wpis w cache nadal istnieje do wygaśnięcia TTL
        fake_redis.down = False
        stale_read = client.get("/bikes/BIKE-01")
        assert stale_read.status_code == 200
        assert stale_read.headers.get("X-Cache") == "HIT"
        assert stale_read.json()["status"] == "free"

    # weryfikacja że w trwałej bazie danych znajduje się aktualny stan rented
    app2 = create_app(
        database_url=db_url,
        redis_client=MemoryRedis(),
        eureka_client=eureka_factory(),
        event_broker=InMemoryEventBroker(),
    )
    with TestClient(app2) as client2:
        fresh_read = client2.get("/bikes/BIKE-01")
        assert fresh_read.status_code == 200
        assert fresh_read.headers.get("X-Cache") == "MISS"
        assert fresh_read.json()["status"] == "rented"


#  odrzucona operacja 409 wycofuje transakcję w bazie i nie usuwa poprawnego cache
def test_rejected_operation_rolls_back_and_keeps_cache(setup_env):
    db_url, fake_redis, eureka_factory = setup_env
    app1 = create_app(
        database_url=db_url,
        redis_client=fake_redis,
        eureka_client=eureka_factory(),
        event_broker=InMemoryEventBroker(),
    )

    with TestClient(app1) as client:
        warm = client.get("/bikes/BIKE-02")
        assert warm.status_code == 200
        assert warm.headers.get("X-Cache") == "MISS"
        assert warm.json()["status"] == "service"

        conflict = client.patch("/bikes/BIKE-02/status", json={"status": "rented"})
        assert conflict.status_code == 409

        cached_read = client.get("/bikes/BIKE-02")
        assert cached_read.status_code == 200
        assert cached_read.headers.get("X-Cache") == "HIT"
        assert cached_read.json()["status"] == "service"

    app2 = create_app(
        database_url=db_url,
        redis_client=MemoryRedis(),
        eureka_client=eureka_factory(),
        event_broker=InMemoryEventBroker(),
    )
    with TestClient(app2) as client2:
        db_read = client2.get("/bikes/BIKE-02")
        assert db_read.status_code == 200
        assert db_read.headers.get("X-Cache") == "MISS"
        assert db_read.json()["status"] == "service"


# brakujący zasób 404 nie jest zapisywany w cache
def test_not_found_is_not_cached(setup_env):
    db_url, fake_redis, eureka_factory = setup_env
    app = create_app(
        database_url=db_url,
        redis_client=fake_redis,
        eureka_client=eureka_factory(),
        event_broker=InMemoryEventBroker(),
    )

    with TestClient(app) as client:
        res = client.get("/bikes/UNKNOWN")
        assert res.status_code == 404
        assert fake_redis.storage == {}


# rozszerzenie endpoint gotowości /ready ok, degraded przy braku Redis, 503 przy awarii DB
def test_readiness_endpoint(setup_env, monkeypatch):
    db_url, fake_redis, eureka_factory = setup_env
    app = create_app(
        database_url=db_url,
        redis_client=fake_redis,
        eureka_client=eureka_factory(),
        event_broker=InMemoryEventBroker(),
    )

    with TestClient(app) as client:
        ok_res = client.get("/ready")
        assert ok_res.status_code == 200
        assert ok_res.json() == {
            "service": "bike-rental-service",
            "status": "ok",
            "database": "ok",
            "cache": "ok",
        }

        fake_redis.down = True
        degraded_res = client.get("/ready")
        assert degraded_res.status_code == 200
        assert degraded_res.json() == {
            "service": "bike-rental-service",
            "status": "degraded",
            "database": "ok",
            "cache": "down",
        }

        def failing_connect():
            raise SQLAlchemyError("Database unreachable")

        monkeypatch.setattr(app.state.engine, "connect", failing_connect)
        down_res = client.get("/ready")
        assert down_res.status_code == 503
        assert down_res.json()["status"] == "error"
        assert down_res.json()["database"] == "down"

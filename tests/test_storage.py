import pytest
from fastapi.testclient import TestClient

from app.cache import MemoryRedis
from app.main import create_app


@pytest.fixture
def setup_env(tmp_path, monkeypatch):
    monkeypatch.setenv("CACHE_PREFIX", "lab2:test:bike-rental-service")
    db_url = f"sqlite:///{(tmp_path / 'test_bike.db').as_posix()}"
    fake_redis = MemoryRedis()
    return db_url, fake_redis


# Weryfikacja Trwałości po restarcie instancji aplikacji
def test_persistence_across_app_restarts(setup_env):
    db_url, fake_redis = setup_env

    app1 = create_app(database_url=db_url, redis_client=fake_redis)
    with TestClient(app1) as client1:
        response = client1.patch("/bikes/BIKE-01/status", json={"status": "rented"})
        assert response.status_code == 200

    # Start nowej instancji aplikacji z pustym cache
    app2 = create_app(database_url=db_url, redis_client=MemoryRedis())
    with TestClient(app2) as client2:
        response = client2.get("/bikes/BIKE-01")
        assert response.status_code == 200
        assert response.json()["status"] == "rented"


# Scenariusz MISS -> HIT rzy HIT repozytorium nie jest wywołane
def test_cache_aside_miss_then_hit(setup_env, monkeypatch):
    db_url, fake_redis = setup_env
    app = create_app(database_url=db_url, redis_client=fake_redis)

    with TestClient(app) as client:
        original_get = app.state.repository.get
        calls = 0

        def counting_get(bike_id: str):
            nonlocal calls
            calls += 1
            return original_get(bike_id)

        monkeypatch.setattr(app.state.repository, "get", counting_get)

        # Pierwszy odczyt baza
        r1 = client.get("/bikes/BIKE-01")
        assert r1.status_code == 200
        assert r1.headers.get("X-Cache") == "MISS"
        assert r1.json()["id"] == "BIKE-01"

        # Drugi odczyt z cache
        r2 = client.get("/bikes/BIKE-01")
        assert r2.status_code == 200
        assert r2.headers.get("X-Cache") == "HIT"
        assert r2.json() == r1.json()
        assert calls == 1


# Unieważnianie pamięci podręcznej po modyfikacji danych
def test_cache_invalidation_after_update(setup_env):
    db_url, fake_redis = setup_env
    app = create_app(database_url=db_url, redis_client=fake_redis)

    with TestClient(app) as client:
        client.get("/bikes/BIKE-01")
        r_hit = client.get("/bikes/BIKE-01")
        assert r_hit.headers.get("X-Cache") == "HIT"

        # Zmiana stanu roweru
        patch_res = client.patch("/bikes/BIKE-01/status", json={"status": "rented"})
        assert patch_res.status_code == 200

        r3 = client.get("/bikes/BIKE-01")
        assert r3.status_code == 200
        assert r3.headers.get("X-Cache") == "MISS"
        assert r3.json()["status"] == "rented"


# Obsługa awarii Cache odporność na brak Redis
def test_cache_failure_handling_bypass(setup_env):
    db_url, fake_redis = setup_env
    app = create_app(database_url=db_url, redis_client=fake_redis)

    with TestClient(app) as client:
        fake_redis.down = True  # Symulacja nagłej awarii

        # Odczyt nadal działa z bazy
        response = client.get("/bikes/BIKE-01")
        assert response.status_code == 200
        assert response.headers.get("X-Cache") == "BYPASS"

        # Zapis do bazy danych musi się powieść
        patch_res = client.patch("/bikes/BIKE-01/status", json={"status": "rented"})
        assert patch_res.status_code == 200

        # Kolejny odczyt potwierdza zapis w bazie mimo niedostępnego Redis
        after_patch = client.get("/bikes/BIKE-01")
        assert after_patch.status_code == 200
        assert after_patch.headers.get("X-Cache") == "BYPASS"
        assert after_patch.json()["status"] == "rented"

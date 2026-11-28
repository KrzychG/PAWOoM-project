import pytest
from fastapi.testclient import TestClient

from app.cache import MemoryRedis
from app.main import create_app


@pytest.fixture
def client(tmp_path, monkeypatch, fake_eureka_factory, fake_broker_factory):
    monkeypatch.setenv("CACHE_PREFIX", "lab1:test:bike-rental-service")
    db_url = f"sqlite:///{(tmp_path / 'test_bikes.db').as_posix()}"
    app = create_app(
        database_url=db_url,
        redis_client=MemoryRedis(),
        eureka_client=fake_eureka_factory(),
        event_broker=fake_broker_factory(),
    )
    with TestClient(app) as test_client:
        yield test_client


# test 1 Healthcheck
def test_health_check(client):
    response = client.get("/health")
    assert response.status_code == 200
    assert response.json() == {"status": "ok", "service": "bike-rental-service"}


# test 2 Odczyt listy i szczegółów znanego zasobu
def test_get_all_bikes_and_single_bike(client):
    list_response = client.get("/bikes")
    assert list_response.status_code == 200
    bikes = list_response.json()
    assert isinstance(bikes, list)
    assert len(bikes) == 2
    assert {b["id"] for b in bikes} == {"BIKE-01", "BIKE-02"}

    detail_response = client.get("/bikes/BIKE-01")
    assert detail_response.status_code == 200
    assert detail_response.json() == {
        "id": "BIKE-01",
        "model": "Veturilo Standard",
        "status": "free",
    }


# test 3 Zapis i odczyt
def test_rent_and_return_bike_success(client):
    rent_response = client.patch("/bikes/BIKE-01/status", json={"status": "rented"})
    assert rent_response.status_code == 200
    assert rent_response.json()["id"] == "BIKE-01"
    assert rent_response.json()["status"] == "rented"

    get_after_rent = client.get("/bikes/BIKE-01")
    assert get_after_rent.status_code == 200
    assert get_after_rent.json()["status"] == "rented"

    return_response = client.patch("/bikes/BIKE-01/status", json={"status": "free"})
    assert return_response.status_code == 200
    assert return_response.json()["status"] == "free"

    get_after_return = client.get("/bikes/BIKE-01")
    assert get_after_return.status_code == 200
    assert get_after_return.json()["status"] == "free"


# test 4 Brak zasobu 404 
def test_unknown_bike_returns_404(client):
    get_response = client.get("/bikes/UNKNOWN")
    assert get_response.status_code == 404
    assert "detail" in get_response.json()

    patch_response = client.patch("/bikes/UNKNOWN/status", json={"status": "rented"})
    assert patch_response.status_code == 404
    assert "detail" in patch_response.json()


# test 5 Niepoprawne dane 422  brak modyfikacji stanu
def test_invalid_status_value(client):
    response = client.patch("/bikes/BIKE-01/status", json={"status": "destroyed"})
    assert response.status_code == 422
    assert "Nieprawidłowy status" in response.json()["detail"]

    get_response = client.get("/bikes/BIKE-01")
    assert get_response.status_code == 200
    assert get_response.json()["status"] == "free"


# test 6 Walidacja schematu Pydantic i długości ID w ścieżce 422 brak zmiany stanu
def test_pydantic_validation_errors_422(client):
    missing_field = client.patch("/bikes/BIKE-01/status", json={})
    assert missing_field.status_code == 422
    assert isinstance(missing_field.json()["detail"], list)

    too_short_id = client.get("/bikes/AB")
    assert too_short_id.status_code == 422
    assert isinstance(too_short_id.json()["detail"], list)

    too_long_id = client.get("/bikes/BIKE-123456789")
    assert too_long_id.status_code == 422
    assert isinstance(too_long_id.json()["detail"], list)

    get_response = client.get("/bikes/BIKE-01")
    assert get_response.status_code == 200
    assert get_response.json()["status"] == "free"


# test 7 Reguła biznesowa / Konflikt 409 rower w naprawie bez zmiany stanu
def test_rent_bike_in_service_should_fail(client):
    response = client.patch("/bikes/BIKE-02/status", json={"status": "rented"})
    assert response.status_code == 409
    assert "w naprawie" in response.json()["detail"]

    get_response = client.get("/bikes/BIKE-02")
    assert get_response.status_code == 200
    assert get_response.json()["status"] == "service"


# test 8 Reguła biznesowa / Konflikt 409 rower już wypożyczony bez zmiany stanu
def test_rent_already_rented_bike_should_fail(client):
    first = client.patch("/bikes/BIKE-01/status", json={"status": "rented"})
    assert first.status_code == 200

    second = client.patch("/bikes/BIKE-01/status", json={"status": "rented"})
    assert second.status_code == 409
    assert "już obecnie wypożyczony" in second.json()["detail"]

    get_response = client.get("/bikes/BIKE-01")
    assert get_response.status_code == 200
    assert get_response.json()["status"] == "rented"

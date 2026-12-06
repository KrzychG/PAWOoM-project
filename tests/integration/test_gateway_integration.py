# testy integracyjne lab4 przez uruchomiona bramke, eureke i obie uslugi

import os

import httpx
import pytest


@pytest.fixture
def client():
    base_url = os.getenv("GATEWAY_URL", "http://127.0.0.1:8080")
    # pominiecie systemowego proxy dla polaczen lokalnych
    with httpx.Client(base_url=base_url, timeout=10.0, trust_env=False) as http:
        yield http


# sprawdzanie health samej bramki bez naglowka z trasy
def test_gateway_process_health(client):
    response = client.get("/health")
    assert response.status_code == 200
    assert response.json() == {"status": "ok", "service": "API-GATEWAY"}
    assert "x-gateway" not in response.headers


# odczyt roweru przez bramke i sprawdzenie naglowkow X-Gateway i X-Cache
def test_bike_read_through_gateway_includes_gateway_and_cache_headers(client):
    first = client.get("/api/bikes/BIKE-01")
    assert first.status_code == 200
    assert first.json()["id"] == "BIKE-01"
    assert first.headers.get("x-gateway") == "lab4"
    first_cache = first.headers.get("x-cache")
    assert first_cache in {"MISS", "HIT", "BYPASS"}

    second = client.get("/api/bikes/BIKE-01")
    assert second.status_code == 200
    assert second.headers.get("x-gateway") == "lab4"
    if first_cache in {"MISS", "HIT"}:
        assert second.headers.get("x-cache") == "HIT"
    else:
        assert second.headers.get("x-cache") == "BYPASS"


# wycena przejazdu przez bramke i wywolanie z lab3
def test_payment_quote_through_gateway_executes_lab3_flow(client):
    response = client.get("/api/payments/quote/BIKE-01?duration_minutes=20")
    assert response.status_code == 200
    assert response.headers.get("x-gateway") == "lab4"
    body = response.json()
    assert body["bike_id"] == "BIKE-01"
    assert body["bike_model"] == "Veturilo Standard"
    assert body["tariff"] == "standard"
    assert body["estimated_cost"] == 12.0


# zmiana statusu przez bramke, uniewaznienie cache i odczyt po zapisie
def test_write_and_subsequent_read_through_gateway(client):
    initial = client.get("/api/bikes/BIKE-01")
    assert initial.status_code == 200
    initial_status = initial.json()["status"]
    target_status = "rented" if initial_status != "rented" else "free"

    try:
        patch_resp = client.patch(
            "/api/bikes/BIKE-01/status",
            json={"status": target_status},
        )
        assert patch_resp.status_code == 200
        assert patch_resp.headers.get("x-gateway") == "lab4"
        assert patch_resp.json()["status"] == target_status

        read_resp = client.get("/api/bikes/BIKE-01")
        assert read_resp.status_code == 200
        assert read_resp.headers.get("x-gateway") == "lab4"
        assert read_resp.json()["status"] == target_status
        assert read_resp.headers.get("x-cache") in {"MISS", "BYPASS"}
    finally:
        # przywrocenie poczatkowego statusu zeby test mozna bylo powtarzac
        restore = client.patch(
            "/api/bikes/BIKE-01/status",
            json={"status": initial_status},
        )
        assert restore.status_code == 200


# przekazanie bledow 409 i 422 z uslugi przez bramke bez zmiany stanu
def test_business_rule_and_validation_errors_forwarded_by_gateway(client):
    conflict_resp = client.patch(
        "/api/bikes/BIKE-02/status",
        json={"status": "rented"},
    )
    assert conflict_resp.status_code == 409
    assert "detail" in conflict_resp.json()
    assert conflict_resp.headers.get("x-gateway") == "lab4"

    check_bike2 = client.get("/api/bikes/BIKE-02")
    assert check_bike2.status_code == 200
    assert check_bike2.json()["status"] == "service"

    invalid_resp = client.patch(
        "/api/bikes/BIKE-01/status",
        json={"status": "destroyed"},
    )
    assert invalid_resp.status_code == 422
    assert "detail" in invalid_resp.json()
    assert invalid_resp.headers.get("x-gateway") == "lab4"


# porownanie 404 z uslugi i 404 z samej bramki
def test_domain_404_vs_unknown_gateway_route_404(client):
    bike_404 = client.get("/api/bikes/UNKNOWN")
    assert bike_404.status_code == 404
    assert "detail" in bike_404.json()
    assert bike_404.headers.get("x-gateway") == "lab4"

    quote_404 = client.get("/api/payments/quote/UNKNOWN")
    assert quote_404.status_code == 404
    assert "detail" in quote_404.json()
    assert quote_404.headers.get("x-gateway") == "lab4"

    unknown_route = client.get("/not-a-route")
    assert unknown_route.status_code == 404
    assert "x-gateway" not in unknown_route.headers

    # wewnetrzny /health uslug nie jest wystawiony w bramce
    internal_health = client.get("/api/health")
    assert internal_health.status_code == 404
    assert "x-gateway" not in internal_health.headers


# pelny przeplyw asynchroniczny przez bramke od oplaty do konsumpcji zdarzenia
def test_async_charge_and_consume_through_gateway(client):
    before = client.get("/api/bikes/BIKE-01")
    assert before.status_code == 200
    original_status = before.json()["status"]

    if original_status == "service":
        reset_res = client.patch("/api/bikes/BIKE-01/status", json={"status": "free"})
        assert reset_res.status_code == 200
    if original_status != "rented":
        rent_res = client.patch("/api/bikes/BIKE-01/status", json={"status": "rented"})
        assert rent_res.status_code == 200

    try:
        charge_res = client.post(
            "/api/payments/charge",
            json={
                "user_id": "usr_gw_lab5",
                "bike_id": "BIKE-01",
                "duration_minutes": 15,
            },
        )
        assert charge_res.status_code == 201
        assert charge_res.headers.get("x-gateway") == "lab4"
        tx_id = charge_res.json()["transaction_id"]

        consume_res = client.post("/api/bikes/consume-events")
        assert consume_res.status_code == 200
        assert consume_res.headers.get("x-gateway") == "lab4"
        assert consume_res.json()["consumed_messages"] >= 1
        assert consume_res.json()["unique_events_processed"] >= 1

        after_bike = client.get("/api/bikes/BIKE-01")
        assert after_bike.status_code == 200
        assert after_bike.json()["status"] == "free"

        events_res = client.get("/api/bikes/BIKE-01/events")
        assert events_res.status_code == 200
        assert events_res.headers.get("x-gateway") == "lab4"
        events_body = events_res.json()
        assert events_body["rides_count"] >= 1
        assert any(item["transaction_id"] == tx_id for item in events_body["events"])
    finally:
        if original_status != "free":
            client.patch("/api/bikes/BIKE-01/status", json={"status": original_status})

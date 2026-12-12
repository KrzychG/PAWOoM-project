# System wypożyczalni rowerów miejskich — Projekt mikrousługowy (PAWOoM, LAB1–LAB6)

Projekt realizuje przyrostowo architekturę mikrousługową systemu wypożyczalni rowerów miejskich w ramach przedmiotu **Projektowanie aplikacji webowych opartych o mikrousługi** (**LAB1–LAB6**):

- **LAB1**: `Bike Rental Service` ([app/](app/)) — REST API w FastAPI, modele Pydantic, walidacja (`422`), reguła biznesowa wypożyczenia (`409`) oraz obsługa braku zasobu (`404`).
- **LAB2**: Trwała baza SQLite z SQLAlchemy ([app/database.py](app/database.py), [app/db_models.py](app/db_models.py), [app/repository.py](app/repository.py)), pamięć podręczna *cache-aside* w Redis ([app/cache.py](app/cache.py), `X-Cache: MISS/HIT/BYPASS`, `TTL`, unieważnianie po `COMMIT`) oraz endpoint gotowości `/ready`.
- **LAB3**: Druga mikrousługa `Payment Service` ([payment_service/](payment_service/)), rejestracja i odnajdywanie usług w **Eureka** ([shared/eureka.py](shared/eureka.py), [eureka-server/](eureka-server/)) oraz synchroniczne wywołania HTTP przez `do_service()` z mapowaniem błędów `404`/`422`/`502`/`503`.
- **LAB4**: Wspólny punkt wejścia **API Gateway** w Spring Cloud Gateway WebFlux ([gateway/](gateway/), `:8080`) z jawnymi trasami `lb://`, `StripPrefix=1` i nagłówkiem diagnostycznym `X-Gateway: lab4`.
- **LAB5**: Asynchroniczna komunikacja przez **RabbitMQ** ([shared/messaging.py](shared/messaging.py), wymiennik `pawoom.events`, klucz `ride.charged`, kolejka `bike.payment-events`), ręczne potwierdzanie `ACK`/`NACK`, idempotentność po `event_id` w SQLite (`processed_events`, `bike_events`) oraz unieważnienie Redis po konsumpcji.
- **LAB6**: Pełna konteneryzacja i orkiestracja w **Docker** i **Docker Compose** ([compose.yaml](compose.yaml), obrazy wieloetapowe dla JVM, użytkownik `appuser`, izolacja sieciowa `expose` vs `ports`, kontrole `healthcheck`, `depends_on` i trwały wolumen `bike_data`).

---

## 1. Autorzy i podział odpowiedzialności

Projekt realizowany **indywidualnie (1 osoba)**:

- **Autor:** Krzysztof Hurniak, nr albumu: 131443
  - **Mikrousługa 1 — `BIKE-RENTAL-SERVICE` ([app/main.py](app/main.py)):** zarządzanie flotą rowerów (`free`, `rented`, `service`), reguła biznesowa wypożyczeń (`409`), trwała baza SQLite, cache-aside w Redis, rejestracja w Eurece oraz idempotentny konsument zdarzeń RabbitMQ. Endpointy: `GET /bikes`, `GET /bikes/{bike_id}`, `PATCH /bikes/{bike_id}/status`, `GET /bikes/{bike_id}/events`, `POST /bikes/consume-events` oraz wewnętrzne `GET /health` i `GET /ready`.
  - **Mikrousługa 2 — `PAYMENT-SERVICE` ([payment_service/app/main.py](payment_service/app/main.py)):** obsługa taryf minutowych, wycena przejazdów, naliczanie opłat z weryfikacją stanu roweru przez Eurekę oraz publikacja zdarzeń `RideCharged` do RabbitMQ. Endpointy: `GET /payments/tariffs`, `GET /payments/quote/{bike_id}`, `POST /payments/charge`, `GET /payments/transactions` oraz wewnętrzny `GET /health`.
  - **Infrastruktura i testy:** konfiguracja `eureka-server/`, `gateway/`, pliki `Dockerfile`, `.dockerignore`, `compose.yaml`, 32 testy jednostkowe/komponentowe (`tests/test_*.py`) oraz 7 testów integracyjnych przez bramkę (`tests/integration/test_gateway_integration.py`).

---

## 2. Opis domeny biznesowej i granice kontekstów (DDD)

### Problem biznesowy i granice odpowiedzialności

System wspiera wypożyczanie rowerów miejskich oraz rozliczanie opłat za przejazdy. Domenę podzielono zgodnie z podejściem *Domain-Driven Design (DDD)* na dwa odrębne konteksty ograniczone (*Bounded Contexts*), tak aby granice usług wynikały z odpowiedzialności biznesowej, a nie z technicznego rozbicia pojedynczych tabel:

- **`BIKE-RENTAL-SERVICE` odpowiada za:**
  - trwałe przechowywanie listy rowerów, ich modeli i aktualnego statusu (`free`, `rented`, `service`),
  - egzekwowanie reguły biznesowej przejść stanów przed zatwierdzeniem transakcji w SQLite,
  - udostępnianie REST API stanu floty i historii rozliczonych przejazdów roweru,
  - obsługę pamięci podręcznej Redis dla odczytu szczegółów roweru oraz idempotentne przetwarzanie zdarzeń `RideCharged`.
- **`BIKE-RENTAL-SERVICE` NIE odpowiada za:** naliczanie opłat, stawki taryfowe, logikę wyceny przejazdów ani przechowywanie historii transakcji płatniczych.
- **`PAYMENT-SERVICE` odpowiada za:**
  - definicję cennika (`standard`, `ebike`, opłata startowa `unlock_fee`),
  - wyliczanie szacowanego kosztu przejazdu na podstawie modelu roweru pobranego przez API wypożyczalni,
  - walidację biznesową przed naliczeniem opłaty (blokada opłaty dla roweru w statusie `service`), rejestrację transakcji oraz publikację zdarzeń `RideCharged`.
- **`PAYMENT-SERVICE` NIE odpowiada za:** zmianę statusu roweru bezpośrednio w bazie wypożyczalni, dostęp do tabel SQLite (`bikes`, `bike_events`, `processed_events`) ani do instancji Redis wypożyczalni.

### Słownik pojęć domenowych (*Ubiquitous Language*)

1. **Bike (Rower):** zasób domenowy identyfikowany unikatowym kodem tekstowym (`id` o długości 3–10 znaków, np. `BIKE-01`), posiadający nazwę `model` i aktualny `status`.
2. **Status:** stan dostępności roweru we flocie: `free` (wolny, gotowy do wypożyczenia), `rented` (aktualnie wypożyczony) lub `service` (wycofany do naprawy).
3. **Rental (Wypożyczenie):** zmiana stanu roweru z `free` na `rented`, blokująca równoczesne wypożyczenie przez kolejną osobę.
4. **Tariff / Quote (Taryfa i Wycena):** kalkulacja kosztu przejazdu na podstawie czasu (`duration_minutes`) i rodzaju roweru (`standard`: 0,50 PLN/min; `ebike`: 0,80 PLN/min + 2,00 PLN opłaty startowej).
5. **Charge / Transaction (Rozliczenie):** operacja naliczenia opłaty za przejazd, tworząca transakcję w `PAYMENT-SERVICE` i wyzwalająca zdarzenie domenowe `RideCharged`.
6. **RideCharged:** fakt dokonany informujący o opłaceniu przejazdu danego roweru, po odebraniu którego `BIKE-RENTAL-SERVICE` zapisuje historię jazdy i przywraca wypożyczony rower do stanu `free`.

### Zestawienie mikrousług i właścicieli danych

| Mikrousługa | Odpowiedzialność biznesowa | Własne dane / Magazyn | Reguły biznesowe (`409 Conflict`) |
|---|---|---|---|
| `BIKE-RENTAL-SERVICE` | Zarządzanie flotą rowerów, statusami i historią rozliczonych jazd | SQLite (`/data/app.db`: tabele `bikes`, `processed_events`, `bike_events`) + Redis (`{CACHE_PREFIX}:bike:{id}`) | Zakaz wypożyczenia roweru będącego w naprawie (`service -> rented`) lub już wypożyczonego (`rented -> rented`) |
| `PAYMENT-SERVICE` | Cenniki, wyceny przejazdów i naliczanie opłat | Pamięć procesu (`app.state.transactions`, stałe taryfy `TARIFF_RATES`) — brak dostępu do bazy wypożyczalni | Zakaz rozliczenia przejazdu dla roweru wycofanego do serwisu (`status == "service"`) |

### Diagram granic kontekstów (DDD) i własności danych

![Granice odpowiedzialności usług (DDD) i własność danych](docs/img/granice-kontekstow-ddd.png)

<details>
<summary>Rozwiń: analiza architektur (LAB1) oraz porównanie pamięci procesu, SQLite i Redis (LAB2)</summary>

#### Porównanie wariantów architektury (LAB1)

| Cecha | Monolit | Modularny monolit | Mikrousługi (projekt docelowy) |
|---|---|---|---|
| **Uruchomienie** | Jeden proces | Jeden proces | Osobne kontenery (`bike-rental-service`, `payment-service`) |
| **Komunikacja** | Wywołania funkcji w pamięci | Wywołania interfejsów modułów | HTTP/REST przez Eurekę + RabbitMQ (AMQP) |
| **Wdrożenie** | Całość razem | Całość razem | Usługi niezależnie (osobne `Dockerfile`) |
| **Baza danych** | Wspólna baza | Logiczny podział tabel | Osobna własność danych (`Database per Service`) |
| **Awaria procesu** | Wyłącza cały system | Wyłącza cały system | Izolowana do usługi (zależności obsługiwane kontrolowanym `503` / kolejką) |

1. **Dlaczego usługi mogą być mikroserwisami?** Każda ma wyznaczoną, spójną granicę biznesową (DDD), własny model i magazyn danych, niezależny kontrakt HTTP/AMQP oraz działa jako osobny proces/kontener bez współdzielenia pamięci ani tabel.
2. **Dlaczego usługi nie są tylko klasami lub modułami?** Każda posiada własną fabrykę `create_app()`, osobny cykl życia `lifespan`, własny port, osobny obraz `Dockerfile` i może być restartowana oraz wdrażana niezależnie (np. `docker compose restart payment-service`).
3. **Jak wyglądałby system jako monolit?** Obsługa floty rowerów i rozliczeń płatniczych działałaby w jednym procesie FastAPI ze wspólną bazą danych, a naliczenie opłaty i zwolnienie roweru odbywałoby się przez bezpośrednie wywołania metod w pamięci zamiast wywołań HTTP przez Eurekę i zdarzeń w RabbitMQ.
4. **Co zmieniło się po podzieleniu systemu na mikroserwisy?** Doszły osobne procesy/kontenery, własność danych (*Database per Service*), komunikacja sieciowa (REST + AMQP), rejestr usług Eureka, bramka API Gateway oraz brak wspólnych transakcji bazodanowych między usługami (zastąpionych spójnością ostateczną i choreografią Sagi).
5. **Jakie koszty wprowadza komunikacja sieciowa?** Większe opóźnienia (narzut TCP/HTTP/AMQP i serializacji JSON), ryzyko czasowej niedostępności odbiorcy lub brokera, konieczność konfiguracji timeoutów, mapowania błędów (`502`/`503`), ręcznych potwierdzeń `ACK`/`NACK`, idempotentności konsumenta po `event_id` oraz utrzymania wielu kontenerów.
6. **Czy w tym problemie mikroserwisy są rzeczywiście uzasadnione?** Dla małego prototypu o dwóch zasobach na starcie prostszy w utrzymaniu byłby modularny monolit, lecz przy rozwoju systemu miejskiego rozdzielenie szybkich operacji blokowania floty rowerów od rozliczeń finansowych (inna dynamika zmian, bezpieczeństwo, komunikacja zdarzeniowa) ma praktyczne uzasadnienie.

##### Wariant A — Monolit (LAB1)

```mermaid
flowchart TB
    Client["Klient (HTTP)"]

    subgraph Process["Jeden proces aplikacji (Monolit)"]
        Bikes["Obsługa wypożyczeń rowerów"]
        Payments["Obsługa płatności i taryf"]
        Users["Użytkownicy i powiadomienia"]
        Payments -->|"wywołanie funkcji w kodzie"| Bikes
    end

    DB[("Jedna wspólna baza danych")]

    Client -->|"HTTP"| Process
    Process --> DB
```

##### Wariant B — Modularny monolit (LAB1)

```mermaid
flowchart TB
    Client["Klient (HTTP)"]

    subgraph Process["Jeden proces aplikacji (Modularny monolit)"]
        subgraph ModA["Moduł Bike Rental"]
            A1["Logika floty i reguła wypożyczeń"]
        end
        subgraph ModB["Moduł Payment"]
            B1["Taryfy, wyceny i transakcje"]
        end
        B1 -->|"wywołanie interfejsu modułu w kodzie"| A1
    end

    DB[("Wspólna baza danych (logiczny podział tabel)")]

    Client -->|"HTTP"| Process
    ModA --> DB
    ModB --> DB
```

##### Wariant C — Mikrousługi (LAB1)

```mermaid
flowchart TB
    Client["Klient (HTTP)"]
    GW["API Gateway (:8080)"]

    subgraph ProcA["Proces 1: BIKE-RENTAL-SERVICE (:8101)"]
        S1["Zarządzanie flotą rowerów"]
    end

    subgraph ProcB["Proces 2: PAYMENT-SERVICE (:8102)"]
        S2["Taryfy, wyceny i rozliczenia"]
    end

    DBA[("Bike DB (SQLite) + Redis")]
    DBB[("Własny magazyn płatności")]
    RMQ["RabbitMQ (RideCharged)"]

    Client -->|"HTTP"| GW
    GW -->|"HTTP"| S1
    GW -->|"HTTP"| S2
    S2 -->|"HTTP (Eureka)"| S1
    S2 -.->|"AMQP"| RMQ
    RMQ -.->|"AMQP"| S1
    S1 --> DBA
    S2 --> DBB
```

#### Porównanie pamięci procesu (LAB1), SQLite i Redis (LAB2)

| Cecha | Pamięć procesu RAM (`dict`) | Baza SQLite (`/data/app.db`) | Redis jako cache-aside |
|---|---|---|---|
| **Rola** | Tymczasowy magazyn w procesie | Trwały zapis stanu (`bikes`, `bike_events`, `processed_events`) | Odtwarzalna kopia odczytu `GET /bikes/{bike_id}` |
| **Restart aplikacji** | Zmiany znikają | Dane na wolumenie `bike_data` pozostają | Osobny kontener zachowuje wpisy do końca `TTL` |
| **Brak danych** | Stan nieutworzony | Brak rekordu (`404 Not Found`) | `MISS` jest stanem normalnym — odczyt z SQLite |
| **Główna trudność** | Utrata danych po restarcie | Schemat, transakcje, współbieżność zapisów | Nieaktualne dane (*stale cache*), `TTL`, awarie sieciowe |

- **Akceptowalność opóźnień:** krótkie opóźnienie w podglądzie `GET /bikes/{id}` (do `TTL=60s` w razie awarii `DEL`) jest dopuszczalne, bo właściwa zmiana stanu `PATCH /bikes/{id}/status` zawsze sprawdza stan bezpośrednio w transakcji SQLite.
- **Migracja na PostgreSQL:** wymagałaby zmiany sterownika DBAPI (np. `psycopg`), usunięcia specyficznych opcji SQLite (`check_same_thread=False`, `PRAGMA foreign_keys=ON;`), weryfikacji puli połączeń, blokad (`SELECT ... FOR UPDATE`) oraz wdrożenia migracji (Alembic).

</details>

---

## 3. Architektura systemu i konfiguracja kontenerowa (LAB1–LAB6)

### Diagram architektury kontenerowej i sieciowej

![Architektura kontenerowa i sieciowa całego systemu](docs/img/architektura-kontenerowa.png)

### Tabela kontenerów w `compose.yaml`

| Usługa w `compose.yaml` | Obraz / `Dockerfile` | Port wewnętrzny (`expose`) | Port opublikowany (`ports`) | Zmienne środowiskowe, `depends_on` i wolumeny |
|---|---|---|---|---|
| `eureka` | [eureka-server/Dockerfile](eureka-server/Dockerfile) (`maven:3.9.11-eclipse-temurin-21` -> `eclipse-temurin:21-jre-alpine`) | `8761` | `127.0.0.1:8761:8761` | `healthcheck`: `wget` na `/actuator/health` lub `/` |
| `redis` | `redis:7-alpine` | `6379` | Brak (tylko sieć Compose) | `healthcheck`: `redis-cli ping` |
| `rabbitmq` | `rabbitmq:3.13-management-alpine` | `5672` | `127.0.0.1:15672:15672` | `RABBITMQ_DEFAULT_USER=guest`, `RABBITMQ_DEFAULT_PASS=guest`, `healthcheck`: `rabbitmq-diagnostics -q ping` |
| `bike-rental-service` | [Dockerfile](Dockerfile) (`python:3.12-slim`, `appuser`) | `8101` | Brak (tylko sieć Compose) | `SERVICE_NAME=BIKE-RENTAL-SERVICE`, `INSTANCE_HOST=bike-rental-service`, `INSTANCE_IP=bike-rental-service`, `DATABASE_URL=sqlite:////data/app.db`, `REDIS_URL=redis://redis:6379/0`, `EUREKA_SERVER_URL=http://eureka:8761`, `RABBITMQ_URL=amqp://guest:guest@rabbitmq:5672/%2F`, `CACHE_PREFIX=lab6:bike-rental-service`, `CACHE_TTL_SECONDS=60`, wolumen `bike_data:/data`, `depends_on` (`eureka`, `redis`, `rabbitmq` -> `service_healthy`) |
| `payment-service` | [payment_service/Dockerfile](payment_service/Dockerfile) (`python:3.12-slim`, `appuser`) | `8102` | Brak (tylko sieć Compose) | `SERVICE_NAME=PAYMENT-SERVICE`, `INSTANCE_HOST=payment-service`, `INSTANCE_IP=payment-service`, `EUREKA_SERVER_URL=http://eureka:8761`, `RABBITMQ_URL=amqp://guest:guest@rabbitmq:5672/%2F`, `BIKE_SERVICE_NAME=BIKE-RENTAL-SERVICE`, `depends_on` (`eureka`, `rabbitmq`, `bike-rental-service` -> `service_healthy`) |
| `api-gateway` | [gateway/Dockerfile](gateway/Dockerfile) (`maven:3.9.11-eclipse-temurin-21` -> `eclipse-temurin:21-jre-alpine`) | `8080` | `127.0.0.1:8080:8080` | `SERVER_ADDRESS=0.0.0.0`, `GATEWAY_PORT=8080`, `GATEWAY_EUREKA_URL=http://eureka:8761/eureka/`, `depends_on` (`eureka`, `bike-rental-service`, `payment-service` -> `service_healthy`) |

### Kluczowe decyzje kontenerowe i architektoniczne

- **Nazwy DNS w Compose i `INSTANCE_HOST` zamiast `127.0.0.1`:** każdy kontener ma odizolowaną pętlę zwrotną `127.0.0.1`. Dlatego połączenia między kontenerami używają nazw usług z `compose.yaml` (`eureka`, `redis`, `rabbitmq`), a każda usługa zgłasza do Eureki `INSTANCE_HOST` i `INSTANCE_IP` równe swojej nazwie w sieci Compose (`bike-rental-service`, `payment-service`).
- **Nasłuch na `0.0.0.0` oraz izolacja `expose` vs `ports`:** Uvicorn (`--host 0.0.0.0`) i bramka (`SERVER_ADDRESS=0.0.0.0`) przyjmują ruch z wirtualnej sieci Dockera. Porty `8101`, `8102`, `6379` i `5672` używają wyłącznie `expose`, więc jedynym zewnętrznym punktem wejścia API na hoście jest `127.0.0.1:8080:8080` (plus panele diagnostyczne `8761` i `15672`).
- **Trwałość SQLite:** [Dockerfile](Dockerfile) tworzy katalog `/data` z uprawnieniami dla nieuprzywilejowanego użytkownika `appuser`, a `compose.yaml` montuje nazwany wolumen `bike_data:/data`. Dzięki temu `/data/app.db` przetrwa `docker compose down` i ponowny `docker compose up -d`.
- **Spójność, luźne sprzężenie i unikanie antywzorców:**
  - `Payment Service` nigdy nie odpytuje bezpośrednio bazy SQLite ani Redisa wypożyczalni — korzysta wyłącznie z kontraktu HTTP (`GET /bikes/{bike_id}`) i zdarzeń RabbitMQ (`RideCharged`), co chroni przed antywzorcem **monolitu rozproszonego**.
  - Pakiet [shared/](shared/) zawiera wyłącznie cienkie adaptery techniczne ([eureka.py](shared/eureka.py), [messaging.py](shared/messaging.py)) — usługi nie współdzielą modeli domenowych ani ORM (**unikanie pułapki DRY**).
- **Wersjonowanie, *Strangler Fig*, CI/CD i Kubernetes:**
  - Konsument stosuje zasadę *Tolerant Reader* (ignorowanie dodatkowych pól w JSON), a zmiany niekompatybilne można wprowadzać równolegle poprzez wersjonowanie tras w [gateway/src/main/resources/application.yml](gateway/src/main/resources/application.yml) (`/api/v1/bikes/**` i `/api/v2/bikes/**`) lub migrację ze starego systemu wzorcem **Strangler Fig** za bramką.
  - Potok **CI/CD** powinien uruchamiać kolejno: testy jednostkowe z atrapami -> `docker compose build` -> `docker compose up -d` -> testy integracyjne przez bramkę (`pytest tests/integration`).
  - Odwzorowanie na **Kubernetes**: kontenery usług -> `Pod`/`Deployment`, `expose` -> `Service (ClusterIP)`, `api-gateway` -> `Ingress` / `Gateway API`, zmienne -> `ConfigMap`/`Secret`, wolumen `bike_data` -> `PersistentVolumeClaim`, a `healthcheck` -> `livenessProbe` (`/health`) i `readinessProbe` (`/ready`).

---

## 4. Kontrakty komunikacji synchronicznej (API Gateway + REST + Eureka)

### Tabela tras w API Gateway (`:8080`)

Konfiguracja w [gateway/src/main/resources/application.yml](gateway/src/main/resources/application.yml) ma wyłączony automatyczny locator (`discovery.locator.enabled: false`), ustawiony domyślny filtr `AddResponseHeader=X-Gateway, lab4` oraz limity czasu `connect-timeout: 1000` ms i `response-timeout: 5s` (dłuższy niż `timeout=3` s w wywołaniu `PAYMENT-SERVICE -> BIKE-RENTAL-SERVICE`, aby `PAYMENT-SERVICE` zdążył zwrócić kontrolowany błąd `503`).

| Metoda i ścieżka klienta (`:8080`) | ID trasy | Cel w Eurece (`uri`) | Ścieżka wewnętrzna po `StripPrefix=1` | Właściciel danych |
|---|---|---|---|---|
| `GET /api/bikes` | `bikes` | `lb://BIKE-RENTAL-SERVICE` | `/bikes` | `BIKE-RENTAL-SERVICE` |
| `GET /api/bikes/{bike_id}` | `bikes` | `lb://BIKE-RENTAL-SERVICE` | `/bikes/{bike_id}` | `BIKE-RENTAL-SERVICE` |
| `PATCH /api/bikes/{bike_id}/status` | `bikes` | `lb://BIKE-RENTAL-SERVICE` | `/bikes/{bike_id}/status` | `BIKE-RENTAL-SERVICE` |
| `GET /api/bikes/{bike_id}/events` | `bikes` | `lb://BIKE-RENTAL-SERVICE` | `/bikes/{bike_id}/events` | `BIKE-RENTAL-SERVICE` |
| `POST /api/bikes/consume-events` | `bikes` | `lb://BIKE-RENTAL-SERVICE` | `/bikes/consume-events` | `BIKE-RENTAL-SERVICE` |
| `GET /api/payments/tariffs` | `payments` | `lb://PAYMENT-SERVICE` | `/payments/tariffs` | `PAYMENT-SERVICE` |
| `GET /api/payments/quote/{bike_id}` | `payments` | `lb://PAYMENT-SERVICE` | `/payments/quote/{bike_id}` | `PAYMENT-SERVICE` + wywołanie `BIKE-RENTAL-SERVICE` |
| `POST /api/payments/charge` | `payments` | `lb://PAYMENT-SERVICE` | `/payments/charge` | `PAYMENT-SERVICE` |
| `GET /api/payments/transactions` | `payments` | `lb://PAYMENT-SERVICE` | `/payments/transactions` | `PAYMENT-SERVICE` |

- **Endpoint własny bramki:** `GET http://127.0.0.1:8080/health` zwraca `{"status":"ok","service":"API-GATEWAY"}` bez nagłówka `X-Gateway`.
- **Endpointy ukryte (wyłącznie wewnętrzne):** `/health`, `/ready`, `/docs`, `/openapi.json` obu usług nie mają tras w bramce (`GET /api/health` zwraca `404` z bramki bez `X-Gateway`).
- **Komunikacja wewnętrzna usługa–usługa (LAB3):** wywołanie `PAYMENT-SERVICE -> BIKE-RENTAL-SERVICE` (`GET /bikes/{bike_id}`) odbywa się bezpośrednio w sieci wewnętrznej przez Eurekę (`do_service`), bez cofania ruchu przez port `8080` bramki.

### Specyfikacja endpointów `BIKE-RENTAL-SERVICE` (`:8101`, przez bramkę `/api/bikes...`)

Modele Pydantic ([app/models.py](app/models.py)): `BikeSchema(id: str[3..10], model: str[2..], status: "free" | "rented" | "service")` oraz `UpdateStatusSchema(status: str)`. Dane startowe (`seed_initial_data`): `BIKE-01` (`Veturilo Standard`, `free`) i `BIKE-02` (`Veturilo E-Bike`, `service`) — dodawane tylko, gdy brak ich w bazie.

| Metoda i ścieżka | Opis | Sukces | Błędy |
|---|---|---|---|
| `GET /health` *(wewn.)* | Sprawdzenie procesu usługi (bez DB/Redis) | `200 OK`: `{"status": "ok", "service": "bike-rental-service"}` | — |
| `GET /ready` *(wewn.)* | Gotowość SQLite (`SELECT 1`) i Redis (`PING`): `ok` / `degraded` / `error` | `200 OK` | `503` (awaria DB) |
| `GET /bikes` | Lista wszystkich rowerów (`[]` gdy brak) | `200 OK` | — |
| `GET /bikes/{bike_id}` | Odczyt roweru przez *cache-aside* (`X-Cache: MISS \| HIT \| BYPASS`) | `200 OK` | `404`, `422` |
| `PATCH /bikes/{bike_id}/status` | Zmiana statusu w transakcji SQLite + unieważnienie Redis (`DEL`) | `200 OK` | `404`, `409`, `422` |
| `GET /bikes/{bike_id}/events` | Historia zdarzeń `RideCharged` i licznik `rides_count` dla roweru | `200 OK` | `404`, `422` |
| `POST /bikes/consume-events` | Pobranie i idempotentne przetworzenie zdarzeń z kolejki RabbitMQ | `200 OK` | `422`, `503` |

<details>
<summary>Przykładowe żądania, odpowiedzi JSON i formaty błędów dla BIKE-RENTAL-SERVICE</summary>

- **`GET /api/bikes`** (`200 OK`, nagłówek `X-Gateway: lab4`; gdy brak rekordów zwraca `200 OK` i pustą tablicę `[]`):
  ```json
  [
    {
      "id": "BIKE-01",
      "model": "Veturilo Standard",
      "status": "free"
    },
    {
      "id": "BIKE-02",
      "model": "Veturilo E-Bike",
      "status": "service"
    }
  ]
  ```
- **`GET /api/bikes/BIKE-01`** (`200 OK`, nagłówki `X-Gateway: lab4`, `X-Cache: MISS` lub `HIT` lub `BYPASS`):
  ```json
  {
    "id": "BIKE-01",
    "model": "Veturilo Standard",
    "status": "free"
  }
  ```
- **`PATCH /api/bikes/BIKE-01/status`**:
  - Żądanie: `{"status": "rented"}`
  - Odpowiedź (`200 OK`): `{"id": "BIKE-01", "model": "Veturilo Standard", "status": "rented"}`
- **`GET /api/bikes/BIKE-01/events`** (`200 OK`):
  ```json
  {
    "bike_id": "BIKE-01",
    "status": "free",
    "rides_count": 1,
    "events": [
      {
        "event_id": "evt-a1b2c3d4e5f6",
        "event_type": "RideCharged",
        "transaction_id": "tx_0001",
        "duration_minutes": 15,
        "amount": 9.5,
        "occurred_at": "2026-12-08T01:00:00+00:00"
      }
    ]
  }
  ```
- **`POST /api/bikes/consume-events`** (`200 OK`):
  ```json
  {
    "queue": "bike.payment-events",
    "consumed_messages": 1,
    "unique_events_processed": 1
  }
  ```
- **Formaty błędów:**
  - `404 Not Found`: `{"detail": "Nie znaleziono roweru o podanym ID."}` lub `{"detail": "Rower UNKNOWN nie istnieje."}`
  - `409 Conflict`: `{"detail": "Nie można wypożyczyć roweru, który aktualnie znajduje się w naprawie (status: service)."}` lub `{"detail": "Rower jest już obecnie wypożyczony."}`
  - `422 Unprocessable Entity`: `{"detail": "Nieprawidłowy status. Dozwolone to: ['free', 'rented', 'service']"}` albo lista błędów Pydantic/Path (`{"detail": [{"type": "...", "loc": [...], "msg": "..."}]}`).

</details>

### Specyfikacja endpointów `PAYMENT-SERVICE` (`:8102`, przez bramkę `/api/payments...`)

Modele Pydantic ([payment_service/app/models.py](payment_service/app/models.py)): `TariffsSchema`, `QuoteSchema`, `ChargeRequestSchema(user_id[3..32], bike_id[3..10], duration_minutes[1..1440])`, `ChargeResponseSchema`.

| Metoda i ścieżka | Opis | Sukces | Błędy |
|---|---|---|---|
| `GET /health` *(wewn.)* | Sprawdzenie procesu usługi | `200 OK`: `{"status": "ok", "service": "payment-service"}` | — |
| `GET /payments/tariffs` | Aktualny cennik przejazdów (`PLN`) | `200 OK` | — |
| `GET /payments/quote/{bike_id}?duration_minutes=20` | Wycena jazdy z pobraniem modelu roweru z `BIKE-RENTAL-SERVICE` (Eureka) | `200 OK` | `404`, `422`, `502`, `503` |
| `POST /payments/charge` | Weryfikacja roweru przez Eurekę, reguła (`!= service`), publikacja `RideCharged` i zapis transakcji | `201 Created` | `404`, `409`, `422`, `502`, `503` |
| `GET /payments/transactions` | Lista zarejestrowanych transakcji w bieżącej instancji | `200 OK` | — |

<details>
<summary>Przykładowe żądania i odpowiedzi JSON dla PAYMENT-SERVICE</summary>

- **`GET /api/payments/tariffs`** (`200 OK`, nagłówek `X-Gateway: lab4`):
  ```json
  {
    "currency": "PLN",
    "unlock_fee": 2.0,
    "rates_per_minute": {
      "standard": 0.5,
      "ebike": 0.8
    }
  }
  ```
- **`GET /api/payments/quote/BIKE-01?duration_minutes=20`** (`200 OK`):
  ```json
  {
    "bike_id": "BIKE-01",
    "bike_model": "Veturilo Standard",
    "bike_status": "free",
    "tariff": "standard",
    "duration_minutes": 20,
    "unlock_fee": 2.0,
    "rate_per_minute": 0.5,
    "estimated_cost": 12.0,
    "currency": "PLN"
  }
  ```
- **`POST /api/payments/charge`**:
  - Żądanie: `{"user_id": "usr_99", "bike_id": "BIKE-01", "duration_minutes": 15}`
  - Odpowiedź (`201 Created`):
    ```json
    {
      "transaction_id": "tx_0001",
      "user_id": "usr_99",
      "bike_id": "BIKE-01",
      "bike_model": "Veturilo Standard",
      "duration_minutes": 15,
      "tariff": "standard",
      "amount": 9.5,
      "currency": "PLN",
      "status": "completed"
    }
    ```
- **`GET /api/payments/transactions`** (`200 OK`, nagłówek `X-Gateway: lab4`; przed pierwszym rozliczeniem zwraca `[]`):
  ```json
  [
    {
      "transaction_id": "tx_0001",
      "user_id": "usr_99",
      "bike_id": "BIKE-01",
      "bike_model": "Veturilo Standard",
      "duration_minutes": 15,
      "tariff": "standard",
      "amount": 9.5,
      "currency": "PLN",
      "status": "completed"
    }
  ]
  ```
- **Mapowanie błędów zależności w `_fetch_bike_details`:**
  - `404 Not Found` gdy wypożyczalnia nie znalazła roweru,
  - `409 Conflict` w `/charge` gdy rower ma status `"service"`,
  - `502 Bad Gateway` gdy wypożyczalnia zwróciła inny błąd HTTP (np. `500`) lub niekompletny JSON,
  - `503 Service Unavailable` przy braku instancji w Eurece, błędzie połączenia (`URLError`/`TimeoutError`) lub niedostępności RabbitMQ.

</details>

### Działanie pamięci podręcznej Redis (*cache-aside*)

- **Zakres:** cache'owany jest odczyt szczegółów `GET /bikes/{bike_id}`. Lista `GET /bikes` nie jest buforowana, aby nie zarządzać unieważnianiem wielu wariantów zbioru.
- **Klucz i TTL:** adapter `JsonCache` ([app/cache.py](app/cache.py)) buduje klucz `{CACHE_PREFIX}:bike:{bike_id}` (w `compose.yaml`: `lab6:bike-rental-service:bike:BIKE-01`) z czasem życia `CACHE_TTL_SECONDS=60` (`SETEX`).
- **Unieważnianie:** klucz jest usuwany (`DEL`) po udanym `COMMIT` w SQLite zarówno przy ręcznym `PATCH /bikes/{bike_id}/status`, jak i po przetworzeniu zdarzenia `RideCharged` przez konsumenta RabbitMQ.
- **Odporność na awarie (`BYPASS`):** klient Redis ma ustawione `socket_connect_timeout=0.5`, `socket_timeout=0.5` oraz `Retry(NoBackoff(), 0)`. Wyjątki `GET`/`SETEX`/`DEL` nie przerywają odczytu ani zatwierdzonego zapisu w SQLite — endpoint zwraca wtedy nagłówek `X-Cache: BYPASS`.

### Diagram sekwencji przepływu synchronicznego

![Przepływ synchroniczny: API Gateway, Eureka, Redis i SQLite](docs/img/przeplyw-synchroniczny.png)

---

## 5. Kontrakty komunikacji asynchronicznej (RabbitMQ + Saga)

### Charakterystyka przepływu zdarzeniowego (choreografia)

Zamiast sprzężenia czasowego (bezpośredniej modyfikacji bazy wypożyczalni przez płatności), propagacja faktu rozliczenia jazdy działa w modelu **choreografii (wzorzec Saga)**:

| Element AMQP 0-9-1 | Konfiguracja w projekcie |
|---|---|
| **Producent** | `PAYMENT-SERVICE` (`POST /payments/charge`) |
| **Konsument** | `BIKE-RENTAL-SERVICE` (`POST /bikes/consume-events`) |
| **Wymiennik (`Exchange`)** | `pawoom.events` (typ: `topic`, `durable=True`) |
| **Klucz routingu (`Routing Key`)** | `ride.charged` |
| **Kolejka (`Queue`)** | `bike.payment-events` (`durable=True`, bindowana przy starcie aplikacji) |
| **Trwałość wiadomości** | `content_type="application/json"`, `delivery_mode=Persistent` (`2`), `message_id=event_id` |

### Przykładowy ładunek JSON zdarzenia `RideCharged`

```json
{
  "event_id": "evt-7c9e66797425",
  "event_type": "RideCharged",
  "transaction_id": "tx_0001",
  "user_id": "usr_99",
  "bike_id": "BIKE-01",
  "bike_model": "Veturilo Standard",
  "duration_minutes": 15,
  "tariff": "standard",
  "amount": 9.5,
  "currency": "PLN",
  "occurred_at": "2026-12-08T01:00:00+00:00"
}
```

### Potwierdzenia `ACK`/`NACK`, idempotentność i spójność z cache

- **Ręczne potwierdzenia:** `RabbitEventBroker.consume_available()` ([shared/messaging.py](shared/messaging.py)) pobiera wiadomości przez `basic_get(queue=..., auto_ack=False)`. Dopiero po udanym zapisie w bazie wysyła `basic_ack`; w razie wyjątku wysyła `basic_nack(..., requeue=True)`.
- **Idempotentność po `event_id`:** przed zmianą stanu w bazie `BikeRepository.apply_ride_charged_event()` ([app/repository.py](app/repository.py)) sprawdza obecność `event_id` w tabeli `processed_events`. Powtórne dostarczenie tej samej wiadomości (np. po restarcie lub zerwaniu sieci przed `ACK`) pomija ponowny zapis w `bike_events` i zwraca `False`, a broker bezpiecznie potwierdza duplikat przez `basic_ack`.
- **Prawo Postela (*Tolerant Reader*):** konsument pobiera wyłącznie potrzebne pola (`event_id`, `bike_id`, opcjonalnie metadane jazdy) i ignoruje nieznane pola dodatkowe.
- **Unieważnienie cache po konsumpcji:** jeśli zdarzenie zostało zaaplikowane (`applied == True`), `handle_ride_charged` wywołuje `app.state.cache.delete(bike_id)` po zatwierdzeniu transakcji w SQLite, aby kolejny odczyt przez bramkę zwrócił świeży stan `"free"` (`X-Cache: MISS`).

### Diagram sekwencji przepływu asynchronicznego

![Przepływ asynchroniczny: RabbitMQ, idempotentny konsument i unieważnienie Redis](docs/img/przeplyw-asynchroniczny.png)

---

## 6. Instrukcja uruchomienia, testowania i zatrzymania systemu

### Wymagania wstępne

- **Docker Desktop** (z włączonym silnikiem kontenerów),
- **Python 3.12+** (do uruchomienia testów jednostkowych i integracyjnych z hosta; pakiety z [requirements.txt](requirements.txt) / [tests/requirements.txt](tests/requirements.txt)).

### 1. Zbudowanie i uruchomienie całego systemu

```powershell
# Opcjonalnie: wyczyszczenie starych wolumenów przed pierwszym uruchomieniem
docker compose down -v

# Zbudowanie obrazów (Python + wieloetapowe obrazy JVM) i start wszystkich 6 kontenerów
docker compose up --build -d

# Sprawdzenie statusów zdrowia (wszystkie powinny osiągnąć Up / healthy)
docker compose ps
docker compose logs --tail=30 api-gateway bike-rental-service payment-service
```

Panele diagnostyczne na hoście:
- Eureka Dashboard: `http://127.0.0.1:8761/` (`BIKE-RENTAL-SERVICE` i `PAYMENT-SERVICE` jako `UP`)
- RabbitMQ Management: `http://127.0.0.1:15672/` (logowanie: `guest` / `guest`)

### 2. Przykładowe zapytania weryfikujące przez bramkę (`:8080`)

```powershell
# 1. Health samej bramki
curl.exe -i http://127.0.0.1:8080/health

# 2. Sprawdzenie izolacji portów wewnętrznych (oczekiwana odmowa połączenia z hosta)
curl.exe -i http://127.0.0.1:8101/bikes/BIKE-01

# 3. Odczyt z cache-aside (1. odczyt X-Cache: MISS, 2. odczyt X-Cache: HIT, oba X-Gateway: lab4)
curl.exe -i http://127.0.0.1:8080/api/bikes/BIKE-01
curl.exe -i http://127.0.0.1:8080/api/bikes/BIKE-01

# 4. Wypożyczenie roweru (zapis SQLite + unieważnienie Redis)
curl.exe -i -X PATCH http://127.0.0.1:8080/api/bikes/BIKE-01/status -H "Content-Type: application/json" -d "{\"status\":\"rented\"}"

# 5. Wycena przejazdu (przepływ synchroniczny LAB3+LAB4 przez Eurekę)
curl.exe -i "http://127.0.0.1:8080/api/payments/quote/BIKE-01?duration_minutes=20"

# 6. Naliczanie opłaty (publikacja RideCharged do RabbitMQ) i konsumpcja zdarzenia (LAB5)
curl.exe -i -X POST http://127.0.0.1:8080/api/payments/charge -H "Content-Type: application/json" -d "{\"user_id\":\"usr_99\",\"bike_id\":\"BIKE-01\",\"duration_minutes\":15}"
curl.exe -i -X POST http://127.0.0.1:8080/api/bikes/consume-events
curl.exe -i http://127.0.0.1:8080/api/bikes/BIKE-01/events
```

### 3. Uruchomienie testów automatycznych (`pytest`)

```powershell
# Przygotowanie wirtualnego środowiska na hoście (jeśli jeszcze nie istnieje)
python -m venv .venv
.\.venv\Scripts\python.exe -m pip install -r requirements.txt

# 1. Testy jednostkowe i komponentowe w izolacji (MemoryRedis, FakeEurekaClient, InMemoryEventBroker)
.\.venv\Scripts\python.exe -m pytest tests/test_bikes.py tests/test_storage.py tests/test_payment_service.py tests/test_async_messaging.py -v

# 2. Testy integracyjne przez uruchomioną bramkę kontenerową (:8080)
.\.venv\Scripts\python.exe -m pytest tests/integration/test_gateway_integration.py -v

# 3. Pełny zestaw naraz wymaga działającego `docker compose up -d` na porcie :8080)
.\.venv\Scripts\python.exe -m pytest -q
```

### 4. Zatrzymanie środowiska

```powershell
# Zatrzymanie kontenerów z zachowaniem wolumenu bike_data (/data/app.db)
docker compose down

# Zatrzymanie wraz z usunięciem wolumenu bazy danych
docker compose down -v
```

---

## 7. Wyniki weryfikacji i eksperymentów awarii (LAB1–LAB6)

### Zbiorcza tabela scenariuszy weryfikacyjnych i awarii

| Etap | Scenariusz weryfikacyjny | Działanie i warunki | Obserwowany rezultat i wniosek |
|---|---|---|---|
| **LAB1 / LAB2** | Pamięć RAM vs trwała baza SQLite przy restarcie | W LAB1 po `PATCH` i restarcie `uvicorn` zmiana znikała; w LAB2 zapis `BIKE-01 -> rented` i restart procesu z pustym Redisem | Dane przetrwały restart w `app.db` (`GET` zwraca `"rented"`), co potwierdzają też testy `test_persistence_across_app_restarts` |
| **LAB2** | *Cache-aside* (`MISS -> HIT`), `TTL`, awaria Redis (`BYPASS`) i *stale cache* | Wywołania `GET /bikes/BIKE-01`, zapis `PATCH`, wyłączenie Redis (`BYPASS`) oraz symulacja błędu `DEL` | Przy HIT `repository.get` nie jest wywoływane (`calls == 1`); przy awarii Redis API działa dalej z `X-Cache: BYPASS`; nieudany `DEL` pozostawia nieaktualny wpis maks. do końca `TTL=60s` (`test_stale_cache_after_failed_invalidation`) |
| **LAB3** | Niedostępność usługi zależnej (`BIKE-RENTAL-SERVICE`) | Zatrzymanie `bike-rental-service` (lub błąd `URLError`/`TimeoutError` w testach) i wywołanie `/payments/quote/BIKE-01` | `PAYMENT-SERVICE` zwraca kontrolowany błąd `503 Service Unavailable`, podczas gdy jego `/health` nadal zwraca `200 OK` |
| **LAB4** | Brak zasobu `404` vs brak trasy `404` vs błędy `409`/`422` przez bramkę | `GET /api/bikes/UNKNOWN`, `GET /not-a-route`, `GET /api/health`, `PATCH` na `BIKE-02` (`409`) i `"destroyed"` (`422`) | Brak zasobu zwraca `404` z nagłówkiem `X-Gateway: lab4`; brak trasy w bramce (`/not-a-route`, `/api/health`) zwraca `404` bez `X-Gateway`; `409` i `422` przechodzą przez bramkę bez zmiany stanu DB |
| **LAB4** | Zatrzymanie usługi i jej ponowne uruchomienie (odświeżenie rejestru) | Zatrzymanie `payment-service` (oraz osobno `bike-rental-service`), następnie ponowny start usługi przy działającej Eurece i bramce | Podczas zatrzymania `payment-service` jej trasy zwracają `503`/błąd połączenia, a `/api/bikes/...` nadal działa; po restarcie usługi bramka automatycznie przywraca `200 OK` bez restartu `api-gateway` po odświeżeniu kopii rejestru (**ok. 15–30 s**) |
| **LAB4** | Zatrzymanie samej bramki `api-gateway` | `docker compose stop api-gateway` (lub `Ctrl+C` procesu bramki) przy uruchomionych usługach i Eurece | Klient zewnętrzny na `127.0.0.1:8080` otrzymuje odmowę połączenia TCP (*Connection refused*, brak odpowiedzi HTTP — to nie jest `500` ani `503`), podczas gdy procesy usług wewnętrznych działają dalej |
| **LAB5** | Buforowanie w kolejce RabbitMQ, duplikat `event_id`, brak publikacji przy `409`/`422`, awaria i wznowienie brokera | Wywołanie `/payments/charge` przed konsumpcją; duplikat `event_id`; niepoprawne żądania `404`/`409`/`422`; `docker compose stop rabbitmq` -> próba `/api/payments/charge` i `/api/bikes/consume-events` -> `docker compose start rabbitmq` | Wiadomość oczekuje w `bike.payment-events` (`Ready: 1`); duplikat `event_id` nie zmienia stanu powtórnie (nawet po restarcie); odrzucone żądania nie publikują zdarzeń; wyłączony broker daje `503 Service Unavailable` bez zapisu transakcji, a po wznowieniu (`start rabbitmq`) publikacja i konsumpcja wracają automatycznie bez restartu usług |
| **LAB6** | Start całego stosu z `compose.yaml` | `docker compose up --build -d`, `docker compose ps` i odczyt `http://127.0.0.1:8761/eureka/apps` | Wszystkie 6 kontenerów w stanie `Up (healthy)`; w Eurece widnieją wyłącznie `bike-rental-service:8101` (`UP`) i `payment-service:8102` (`UP`) |
| **LAB6** | Izolacja sieciowa usług za bramką (`expose` vs `ports`) | `GET http://127.0.0.1:8080/api/bikes/BIKE-01` vs próba TCP na `127.0.0.1` porty `8101`, `8102`, `6379`, `5672` | Bramka zwróciła `200` z `X-Gateway: lab4`; wszystkie 4 porty wewnętrzne odrzuciły połączenie z hosta (`10061 WSAECONNREFUSED`) |
| **LAB6** | Trwałość wolumenu po `docker compose down` / `up -d` | `PATCH /api/bikes/BIKE-01/status` (`rented`), `docker compose down`, `docker compose up -d`, `GET /api/bikes/BIKE-01` i `.../events` | Po odtworzeniu kontenerów `GET /api/bikes/BIKE-01` zwróciło `200`, `X-Cache: MISS`, `status: "rented"`, a `events` zachowało historię |
| **LAB6** | Restart pojedynczego kontenera usługi | `docker compose restart payment-service`, `docker compose logs --tail=8 payment-service`, `GET /api/payments/quote/BIKE-01?duration_minutes=15` | Kontener podniósł się niezależnie (`Uvicorn running on http://0.0.0.0:8102`) i obsłużył wycenę przez bramkę (`200`, `9.5 PLN`) |

### Zrzuty ekranu potwierdzające działanie systemu

- **Panel Eureka (`http://127.0.0.1:8761/`) — obie usługi zarejestrowane jako `UP` pod nazwami kontenerowymi:**

  ![Widok zarejestrowanych usług w panelu Eureka](docs/img/eureka-up.png)

- **Panel RabbitMQ Management (`http://127.0.0.1:15672/#/queues`) — trwała kolejka `bike.payment-events` (`D`) z oczekującą wiadomością (`Ready: 1`):**

  ![Trwała kolejka bike.payment-events w panelu RabbitMQ Management](docs/img/rabbitmq-queues.png)

- **Status kontenerów i izolacji portów (`docker compose ps` — wszystkie 6 kontenerów `Up (healthy)`):**

  ![Status 6 zdrowych kontenerów i portów w docker compose ps](docs/img/docker-ps.png)

- **Wynik pełnego zestawu testów automatycznych (`pytest -q` — `39 passed`):**

  ![Wynik testów automatycznych pytest](docs/img/docker-ps-pytest.png)

### Ograniczenia rozwiązania

- **Pamięć procesu w `PAYMENT-SERVICE`:** lista `app.state.transactions` w `PAYMENT-SERVICE` nie jest zapisywana w osobnej bazie danych — po restarcie kontenera `payment-service` lista transakcji jest pusta, a licznik `tx_0001` startuje od początku (podczas gdy historia zdarzeń w `BIKE-RENTAL-SERVICE` pozostaje trwała w SQLite).
- **Brak atomowości między bazą danych a Redisem i RabbitMQ:** `COMMIT` w SQLite i `DEL` w Redis nie stanowią wspólnej transakcji (ryzyko *stale cache* do czasu wygaśnięcia `TTL=60s` przy awarii Redisa). Analogicznie w `PAYMENT-SERVICE` brak wzorca *Transactional Outbox* dla publikacji AMQP.
- **Współbieżność i brak migracji schematu w SQLite:** SQLite jest odpowiedni dla pojedynczej instancji w środowisku rozwojowym, ale nie nadaje się do równoległych zapisów z wielu replik; ponadto `Base.metadata.create_all()` tworzy nowe tabele, ale nie migruje zmian kolumn w istniejącym pliku bazy.
- **Pojedynczy punkt awarii i brak uwierzytelniania:** uruchomiona jest jedna instancja bramki oraz rejestru, a endpointy nie weryfikują tożsamości użytkowników (JWT/OAuth2).

---

## 8. Wykorzystana dokumentacja techniczna (EK_03)

| Źródło oficjalnej dokumentacji | Rozwiązywany problem | Zastosowane rozwiązanie w kodzie / konfiguracji | Sposób weryfikacji |
|---|---|---|---|
| [FastAPI — Request Body, Handling Errors, Lifespan, Async Tests](https://fastapi.tiangolo.com/tutorial/body/) | Kontrakt HTTP, walidacja, obsługa `404`/`409`/`422`, cykl życia zasobów i testy bez portu TCP | `BikeSchema`, `UpdateStatusSchema`, `Path(...)`, `HTTPException`, `lifespan` w `create_app()`, `TestClient` oraz `ASGITransport` + `AsyncClient` | `tests/test_bikes.py` i `tests/test_payment_service.py` |
| [SQLAlchemy 2.0 — Session Basics](https://docs.sqlalchemy.org/en/20/orm/session_basics.html) | Bezpieczny cykl życia sesji na operację i wycofanie zmian przy błędzie reguły biznesowej | `sessionmaker(autocommit=False, autoflush=False)` oraz `with session.begin():` w [app/repository.py](app/repository.py) | `test_persistence_across_app_restarts`, `test_rejected_operation_rolls_back_and_keeps_cache` |
| [redis-py — Connect to Redis](https://redis.io/docs/latest/develop/clients/redis-py/connect/) | Zapobieganie blokowaniu API przy niedostępnym Redisie | `socket_connect_timeout=0.5`, `socket_timeout=0.5`, `Retry(NoBackoff(), 0)` oraz obsługa wyjątków w `JsonCache` (`BYPASS`) | `test_cache_failure_handling_bypass`, `test_stale_cache_after_failed_invalidation` |
| [Netflix Eureka REST Operations](https://github.com/Netflix/eureka/wiki/Eureka-REST-operations) i [py-eureka-client](https://github.com/keijack/python-eureka-client) | Rejestracja usług z Pythona w serwerze Spring Cloud Eureka i zachowanie kodów błędów `404`/`422` | `eureka_context="/eureka"`, `strict_service_error_policy=False`, `do_service(..., timeout=3)` w [shared/eureka.py](shared/eureka.py) i [payment_service/app/main.py](payment_service/app/main.py) | `test_quote_uses_service_discovery_and_lifespan`, `test_quote_maps_404_from_bike_service`, panel `:8761` |
| [Spring Cloud Gateway WebFlux](https://docs.spring.io/spring-cloud-gateway/reference/spring-cloud-gateway-server-webflux/starter.html) i [HTTPX QuickStart](https://www.python-httpx.org/quickstart/) | Jawny routing po nazwie z Eureki, usuwanie prefiksu `/api`, timeouty i testy integracyjne HTTP | `discovery.locator.enabled=false`, `lb://`, `Path`, `StripPrefix=1`, `AddResponseHeader=X-Gateway, lab4`, `response-timeout: 5s` oraz `httpx.Client(trust_env=False)` | `tests/integration/test_gateway_integration.py` |
| [RabbitMQ AMQP Concepts, Confirms, Queues](https://www.rabbitmq.com/docs/confirms) i [Pika Channel](https://pika.readthedocs.io/en/stable/modules/channel.html) | Trwałe dostarczanie zdarzeń bez utraty wiadomości podczas błędu przetwarzania | Wymiennik `topic` i kolejka `durable=True`, `DeliveryMode.Persistent`, `auto_ack=False`, `basic_ack` / `basic_nack(requeue=True)` w [shared/messaging.py](shared/messaging.py) | `tests/test_async_messaging.py` i `test_async_charge_and_consume_through_gateway` |
| [Docker Docs — Dockerfile, Multi-stage, Compose](https://docs.docker.com/reference/compose-file/) | Lekkie obrazy JVM bez Mavena, nieuprzywilejowany użytkownik, kolejność startu i trwałość danych | Etap `build` + `eclipse-temurin:21-jre-alpine`, `USER appuser`, `expose` vs `ports`, `healthcheck` + `depends_on`, wolumen `bike_data:/data` | `docker compose up --build -d`, `docker compose ps`, test izolacji portów i `down`/`up` |

# Bike Rental Service (Usługa Wypożyczalni Rowerów)

Projekt pierwszej mikrousługi systemu wypożyczalni rowerów miejskich, rozwijany w ramach przedmiotu **Projektowanie aplikacji webowych opartych o mikrousługi** (**LAB1 — Od problemu do własnej mikrousługi** oraz **LAB2 — Zapisywanie danych w bazie i obsługa cache**) w technologii **Python + FastAPI + SQLAlchemy + SQLite + Redis**.

### Zmiany względem wersji LAB1

W ramach etapu **LAB2** zachowano w całości temat usługi, kontrakt HTTP/REST, identyfikatory tekstowe (`BIKE-01`, `BIKE-02`), modele Pydantic, fabrykę `create_app(...)` oraz regułę biznesową z LAB1, przenosząc jednocześnie magazyn danych:
* **Z pamięci procesu (`dict`) do trwałej bazy SQLite** z wykorzystaniem ORM SQLAlchemy (`app/database.py`, `app/db_models.py`, `app/repository.py`) — zmiany przeżywają restart procesu `uvicorn`.
* **Dodano warstwę cache-aside w Redis** (`app/cache.py`) dla odczytu pojedynczego roweru `GET /bikes/{bike_id}` z nagłówkiem diagnostycznym `X-Cache` (`MISS`, `HIT`, `BYPASS`), obsługą TTL oraz bezpiecznym obejściem awarii Redis.
* **Dodano opcjonalny endpoint gotowości `/ready`** sprawdzający połączenie z bazą (`SELECT 1`) i cache (`PING`), przy zachowaniu niezmienionego `/health`.
* **Rozbudowano testy** o izolowaną bazę w `tmp_path`, atrapę `MemoryRedis` i 8 testów warstwy persystencji oraz cache (`tests/test_storage.py`).

---

## 1. Opis problemu i odpowiedzialność usługi (Bounded Context)

System wspiera wypożyczanie rowerów miejskich. Złożony system miejski podzielono na mniejsze obszary odpowiedzialności; pierwszą wydzieloną i zaimplementowaną usługą jest **`Bike Rental Service`**, zarządzająca flotą rowerów oraz zmianą ich dostępności.

### Granica odpowiedzialności `Bike Rental Service`

* **Usługa odpowiada za:**
  * Trwałe przechowywanie listy rowerów, ich modeli oraz aktualnego statusu (`free`, `rented`, `service`).
  * Egzekwowanie reguł biznesowych przejść stanów przed zatwierdzeniem zmiany w transakcji bazodanowej.
  * Udostępnianie interfejsu HTTP/REST do odczytu stanu floty oraz realizacji wypożyczenia, zwrotu i przekazania roweru do serwisu.
* **Usługa NIE odpowiada za:**
  * Naliczanie opłat minutowych, obsługę taryf, sald i płatności (odpowiedzialność planowanego `Payment Service`).
  * Konta użytkowników, logowanie, autoryzację i weryfikację tożsamości.
  * Śledzenie współrzędnych GPS pojazdów w czasie rzeczywistym oraz wysyłanie powiadomień.

### Własność danych i uzasadnienie podziału (Bounded Context)

* **Dane rowerów (`id`, `model`, `status` w tabeli `bikes`):** wyłącznym właścicielem zapisu tych danych jest `Bike Rental Service`. W docelowym systemie:
  * **Klient (poprzez aplikację mobilną)** inicjuje wypożyczenie (`free -> rented`) oraz zwrot (`rented -> free`).
  * **Operator / serwisant** oznacza rower jako niesprawny (`free -> service`, `rented -> service`) oraz przywraca go po naprawie (`service -> free`).
* **Dane rozliczeniowe (portfele, cenniki, transakcje):** wyłącznym właścicielem jest planowany `Payment Service` — `Payment Service` nie ma prawa zapisywać bezpośrednio do tabeli `bikes` (ani `Bike Rental Service` do tabel `Payment Service`).
* **Uzasadnienie podziału:** granice usług wynikają z **odpowiedzialności biznesowej (Bounded Context)**, a nie z rozbicia pojedynczych tabel bazy danych na osobne serwisy. W kontekście wypożyczalni „rower” oznacza pojazd posiadający stan blokady przed równoczesnym wypożyczeniem; w kontekście płatności istotne są wyłącznie czas przejazdu i identyfikator transakcji.

---

## 2. Podział systemu na usługi, pojęcia domeny i kontrakt komunikacji

### Planowane usługi systemu

| Usługa | Odpowiedzialność biznesowa | Własne dane | Operacje API | Informacje potrzebne od innej usługi |
| :--- | :--- | :--- | :--- | :--- |
| **Bike Rental Service** (LAB1 + LAB2 — zaimplementowana) | Zarządzanie stanem rowerów i regułą ich wypożyczeń z trwałym zapisem i cache odczytu. | Tabela `bikes` (`id`, `model`, `status`) w SQLite + opcjonalna kopia cache w Redis. | `GET /health`, `GET /ready`, `GET /bikes`, `GET /bikes/{bike_id}`, `PATCH /bikes/{bike_id}/status`. | Brak — usługa pozostaje autonomiczna przy weryfikacji własnej reguły biznesowej i persystencji. |
| **Payment Service** (Planowana na kolejne etapy) | Rozliczanie przejazdów, cenniki i obciążanie kont użytkowników. | Własna baza: konta/portfele użytkowników, cenniki, historia transakcji (brak dostępu do tabeli `bikes`). | `POST /payments/charge`, odczyt historii transakcji. | Identyfikator użytkownika, identyfikator roweru i czas trwania wypożyczenia przekazane przez `Bike Rental Service`. |

### Słownik pojęć domeny

1. **Bike (Rower):** podstawowy zasób domenowy identyfikowany unikalnym kodem tekstowym (np. `BIKE-01`, długość 3–10 znaków), posiadający nazwę modelu oraz aktualny status.
2. **Status:** stan określający dostępność roweru we flocie: `free` (wolny, gotowy do wypożyczenia), `rented` (aktualnie wypożyczony przez użytkownika) lub `service` (wyłączony z użytku, w naprawie).
3. **Rental (Wypożyczenie):** zmiana stanu roweru z `free` na `rented`, blokująca możliwość wypożyczenia go przez kolejnego użytkownika.
4. **Maintenance / Service (Serwis):** wyłączenie uszkodzonego pojazdu z ruchu (`service`), uniemożliwiające jego wypożyczenie do czasu przywrócenia stanu `free`.

### Szkic przyszłego kontraktu komunikacji między usługami (HTTP)

Po zakończeniu jazdy (`rented -> free`) w docelowym systemie `Bike Rental Service` (nadawca) wywoła `Payment Service` (odbiorca) w celu naliczenia opłaty *(kontrakt projektowy — niezaimplementowany w kodzie LAB1/LAB2)*:

* **Nadawca:** `Bike Rental Service`
* **Odbiorca:** `Payment Service`
* **Metoda i ścieżka:** `POST /payments/charge`
* **Przykładowe żądanie (JSON):**
  ```json
  {
    "user_id": "usr_99",
    "bike_id": "BIKE-01",
    "duration_minutes": 45
  }
  ```
* **Przykładowa odpowiedź sukcesu (`201 Created`):**
  ```json
  {
    "transaction_id": "tx_abc123",
    "status": "completed",
    "amount": 15.00
  }
  ```
* **Zachowanie przy niedostępności odbiorcy:** zwrócenie roweru w `Bike Rental Service` nie może zostać zablokowane przez awarię płatności — usługa zapisze zdarzenie zakończenia przejazdu lokalnie w swojej bazie (wzorzec Outbox) i ponowi rozliczenie asynchronicznie przez kolejkę wiadomości (np. RabbitMQ) po przywróceniu dostępności `Payment Service`.

---

## 3. Model danych, persystencja i decyzje o cache (LAB2)

### Decyzje projektowe dotyczące danych i cache

| Decyzja | Rozwiązanie i uzasadnienie dla `Bike Rental Service` |
| :--- | :--- |
| **Jakie dane muszą przetrwać restart?** | Rekordy rowerów (`id`, `model`, `status`) przechowywane w bazie SQLite. Użytkownik po restarcie serwera musi widzieć aktualny stan wypożyczeń (`rented`) lub serwisu (`service`), a nie dane zresetowane do wartości startowych. |
| **Jakie tabele i powiązania są potrzebne?** | Jedna tabela domenowa `bikes` (`app/db_models.py`: `BikeRow` z kolumnami `id` PK `String(32)`, `model` `String(100)`, `status` `String(20)`). Model ORM `BikeRow` jest oddzielony od modeli kontraktu API Pydantic (`BikeSchema`, `UpdateStatusSchema` w `app/models.py`). W `app/database.py` włączono `PRAGMA foreign_keys=ON;` na wypadek przyszłych relacji. |
| **Która usługa może je zapisywać?** | Wyłącznie `Bike Rental Service` poprzez warstwę `BikeRepository` (`app/repository.py`). Każda operacja otwiera i zamyka własną sesję (`with self.session_factory() as session:`). |
| **Których danych drugiej usługi tu nie zapisujemy?** | Danych `Payment Service`: sald portfeli, taryf, stawek minutowych ani historii transakcji płatniczych. |
| **Co chroni baza, a co reguła biznesowa?** | **Baza SQLite** chroni unikalność identyfikatora `id` (`PRIMARY KEY`), ograniczenia `NOT NULL` oraz atomowość zapisu (transakcja `with session.begin():` z automatycznym `COMMIT`/`ROLLBACK`). **Reguła biznesowa** w Pythonie (`BikeRepository.update_status`) weryfikuje stan przed zmianą, blokując `service -> rented` i `rented -> rented` kodem `409 Conflict` (ponieważ `SQLite` nie wymusza też długości `String(n)`, ograniczenie długości `3..10` egzekwuje walidacja FastAPI/Pydantic `Path(...)` oraz `Field(...)`). |
| **Jaki odczyt cache'ujemy i jak długo może być nieaktualny?** | Cache'ujemy wyłącznie odczyt szczegółów jednego roweru `GET /bikes/{bike_id}`. Lista `GET /bikes` nie jest cache'owana, aby nie zarządzać unieważnianiem wielu wariantów list przy każdej zmianie statusu. W razie awarii unieważnienia kopia może być nieaktualna maksymalnie przez czas TTL (`60` s). Nie zagraża to podwójnemu wypożyczeniu, ponieważ zapis `PATCH /bikes/{bike_id}/status` zawsze odczytuje i aktualizuje stan bezpośrednio w bazie SQLite w transakcji, pomijając cache. |
| **Jaki prefiks, klucz, TTL i sposób unieważnienia wybieramy?** | Prefiks konfigurowalny przez `CACHE_PREFIX` (domyślnie `lab2:bike-rental-service`), zasób `bike` — klucz ma postać `{CACHE_PREFIX}:bike:{bike_id}`, np. `lab2:bike-rental-service:bike:BIKE-01`. Domyślny `CACHE_TTL_SECONDS=60`. Unieważnianie realizujemy przez `DEL` w Redis (`cache.delete(bike_id)`) wyłącznie **po zatwierdzeniu transakcji (`COMMIT`) w SQLite**. |

### Dane startowe i brak nadpisywania stanu

Przy starcie aplikacji w `lifespan` wywoływane jest `repo.seed_initial_data()`, które dodaje `BIKE-01` (`Veturilo Standard`, `free`) oraz `BIKE-02` (`Veturilo E-Bike`, `service`) **tylko wtedy, gdy danego rekordu jeszcze nie ma w bazie**. Dzięki temu restart procesu nigdy nie nadpisuje zmian zapisanych wcześniej przez API.

---

## 4. Reguła biznesowa

**Roweru o statusie `service` (w naprawie) ani `rented` (już wypożyczony) nie można wypożyczyć.**

* **Dozwolone operacje:**
  * `free -> rented` (`200 OK`) — użytkownik wypożycza dostępny rower.
  * `rented -> free` (`200 OK`) — zwrot roweru po zakończeniu jazdy.
  * `free -> service`, `rented -> service` oraz `service -> free` (`200 OK`) — przekazanie roweru do serwisu i przywrócenie po naprawie.
* **Niedozwolone operacje:**
  * `service -> rented` (`409 Conflict`) — próba wypożyczenia roweru zablokowanego w naprawie.
  * `rented -> rented` (`409 Conflict`) — próba ponownego wypożyczenia roweru już zajętego przez innego użytkownika.
* **Brak częściowego zapisu (`commit` / `rollback`):** walidacja wejścia (`422`) odbywa się przed otwarciem transakcji, a weryfikacja istnienia zasobu (`LookupError -> 404`) oraz reguły biznesowej (`ValueError -> 409`) wykonywana jest wewnątrz `with session.begin():` przed modyfikacją wiersza. Wyjątek powoduje wycofanie transakcji (`ROLLBACK`) bez wywołania `cache.delete(bike_id)`, dzięki czemu stan w SQLite i cache pozostaje nienaruszony.

---

## 5. Kontrakt API, obsługa cache i błędy

### Wykaz endpointów

| Metoda | Ścieżka | Opis | Sukces | Możliwe błędy |
| :--- | :--- | :--- | :--- | :--- |
| `GET` | `/health` | Sprawdzenie działania procesu usługi (bez danych domenowych i bez zależności zewnętrznych — kontrakt z LAB1) | `200 OK` | — |
| `GET` | `/ready` | *(Rozszerzenie LAB2)* Kontrola gotowości bazy SQLite (`SELECT 1`) oraz opcjonalnego Redis (`PING`): `ok` / `degraded` (`200`) lub `error` (`503`) | `200 OK` | `503` |
| `GET` | `/bikes` | Pobranie listy wszystkich rowerów z bazy SQLite (`[]` gdy brak danych) | `200 OK` | — |
| `GET` | `/bikes/{bike_id}` | Pobranie szczegółów jednego roweru przez cache-aside (`bike_id`: `str`, 3–10 znaków). Zwraca nagłówek `X-Cache: MISS \| HIT \| BYPASS` | `200 OK` | `404`, `422` |
| `PATCH` | `/bikes/{bike_id}/status` | Zmiana statusu roweru w SQLite i unieważnienie klucza w Redis po udanym `COMMIT` (`bike_id`: `str`, 3–10 znaków; body: `status`) | `200 OK` | `404`, `409`, `422` |

### Pola i typy modeli (`app/models.py`)

* **`BikeSchema` (odpowiedź):**
  * `id: str` — identyfikator roweru (`min_length=3`, `max_length=10`)
  * `model: str` — nazwa modelu (`min_length=2`)
  * `status: Literal["free", "rented", "service"]` — aktualny status
* **`UpdateStatusSchema` (żądanie `PATCH`):**
  * `status: str` — docelowy status (`"free"`, `"rented"` lub `"service"`)

### Przykłady żądań i odpowiedzi JSON

#### 1. `GET /health` -> `200 OK`
```json
{
  "status": "ok",
  "service": "bike-rental-service"
}
```

#### 2. `GET /ready` *(rozszerzenie LAB2)* -> `200 OK` lub `503 Service Unavailable`
```json
{
  "service": "bike-rental-service",
  "status": "ok",
  "database": "ok",
  "cache": "ok"
}
```
*(Gdy SQLite działa, a Redis nie odpowiada, endpoint zwraca `200 OK` ze statusem `"degraded"` i `"cache": "down"`. Gdy baza nie odpowiada, zwraca `503` ze statusem `"error"` i `"database": "down"`.)*

#### 3. `GET /bikes` -> `200 OK`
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
*(Gdy w bazie nie ma żadnych rowerów, endpoint zwraca `200 OK` oraz pustą tablicę `[]`.)*

#### 4. `GET /bikes/BIKE-01` -> `200 OK` (z nagłówkiem `X-Cache: MISS` / `HIT` / `BYPASS`)
```json
{
  "id": "BIKE-01",
  "model": "Veturilo Standard",
  "status": "free"
}
```

#### 5. `PATCH /bikes/BIKE-01/status`
Żądanie:
```json
{
  "status": "rented"
}
```
Odpowiedź (`200 OK`):
```json
{
  "id": "BIKE-01",
  "model": "Veturilo Standard",
  "status": "rented"
}
```

### Obsługa błędów i uzasadnienie kodów statusu

* **`404 Not Found`** — zasób o podanym `bike_id` nie istnieje w bazie (odróżnia brak pojedynczego zasobu od pustej listy `200 []`).
  * Dla `GET /bikes/{bike_id}`:
    ```json
    {
      "detail": "Nie znaleziono roweru o podanym ID."
    }
    ```
  * Dla `PATCH /bikes/{bike_id}/status`:
    ```json
    {
      "detail": "Rower UNKNOWN nie istnieje."
    }
    ```
* **`409 Conflict`** — żądanie ma poprawną składnię i dotyczy istniejącego zasobu, ale narusza regułę biznesową w aktualnym stanie roweru (`service -> rented` lub `rented -> rented`):
  ```json
  {
    "detail": "Nie można wypożyczyć roweru, który aktualnie znajduje się w naprawie (status: service)."
  }
  ```
* **`422 Unprocessable Entity`** — żądanie zawiera niepoprawne dane wejściowe (dwa formaty odpowiedzi FastAPI):
  1. Nieznana wartość `status` (np. `"destroyed"`):
     ```json
     {
       "detail": "Nieprawidłowy status. Dozwolone to: ['free', 'rented', 'service']"
     }
     ```
  2. Automatyczna walidacja Pydantic/Path (brak pola `status`, zły typ JSON lub `bike_id` poza zakresem `3..10` znaków) — pole `detail` jest listą błędów walidacji:
     ```json
     {
       "detail": [
         {
           "type": "missing",
           "loc": ["body", "status"],
           "msg": "Field required",
           "input": {}
         }
       ]
     }
     ```

---

## 6. Konfiguracja, uruchomienie i testy

Polecenia przeznaczone dla **PowerShella** na systemie Windows (Python 3.12+).

### Zmienne środowiskowe

| Zmienna | Domyślna wartość | Opis |
| :--- | :--- | :--- |
| `DATABASE_URL` | `sqlite:///./app.db` | Adres bazy danych SQLAlchemy (`app.db` w katalogu roboczym). |
| `REDIS_URL` | *(brak — używa `REDIS_HOST`/`REDIS_PORT`)* | Pełny adres Redis, np. `redis://localhost:6379/0`. |
| `REDIS_HOST` / `REDIS_PORT` | `127.0.0.1` / `6379` | Host i port Redis używane, gdy `REDIS_URL` nie jest ustawione. |
| `CACHE_PREFIX` | `lab2:bike-rental-service` | Prefiks kluczy Redis (w środowiskach współdzielonych użyj np. `lab2:<album>:bike-rental-service`). |
| `CACHE_TTL_SECONDS` | `60` | Czas życia wpisu cache w sekundach. |

### 1. Uruchomienie lokalnego serwera Redis (Docker Desktop)

```powershell
# Uruchomienie kontenera Redis (lub `docker start lab2-redis`, jeśli już istnieje)
docker run --name lab2-redis -p 127.0.0.1:6379:6379 -d redis:7-alpine

# Sprawdzenie połączenia (oczekiwana odpowiedź: PONG)
docker exec lab2-redis redis-cli ping
```
*(Alternatywnie można uruchomić cały stos aplikacja + Redis poleceniem `docker compose up --build` z pliku `docker-compose.yaml`.)*

### 2. Uruchomienie aplikacji lokalnie

```powershell
# 1. Utworzenie środowiska wirtualnego
python -m venv .venv

# 2. Instalacja zależności
.\.venv\Scripts\python.exe -m pip install -r requirements.txt

# 3. Konfiguracja zmiennych w bieżącym terminalu
$env:DATABASE_URL = 'sqlite:///./app.db'
$env:REDIS_URL = 'redis://localhost:6379/0'
$env:CACHE_PREFIX = 'lab2:bike-rental-service'
$env:CACHE_TTL_SECONDS = '60'

# 4. Uruchomienie serwera ASGI Uvicorn na porcie 8101
.\.venv\Scripts\python.exe -m uvicorn app.main:app --reload --port 8101
```

* Adres usługi: `http://localhost:8101`
* Dokumentacja interaktywna Swagger UI: `http://localhost:8101/docs`
* Sprawdzenie zdrowia i gotowości: `Invoke-RestMethod http://localhost:8101/health`, `Invoke-RestMethod http://localhost:8101/ready`

### 3. Uruchomienie testów automatycznych

Testy korzystają z tymczasowej bazy SQLite w `tmp_path` oraz pamięciowej atrapy `MemoryRedis`, więc działają w pełni niezależnie bez uruchomionego Dockera ani serwera Redis:

```powershell
.\.venv\Scripts\python.exe -m pytest -v
```

---

## 7. Weryfikacja, testy i scenariusze LAB1/LAB2

### Zautomatyzowane testy API (`tests/test_bikes.py` — 8 testów)

1. `test_health_check` — sprawdza `GET /health` (`200` oraz `{"status": "ok", "service": "bike-rental-service"}`).
2. `test_get_all_bikes_and_single_bike` — sprawdza `GET /bikes` (`200`, 2 rekordy startowe) i `GET /bikes/BIKE-01` (`200`, wszystkie pola).
3. `test_rent_and_return_bike_success` — wykonuje `PATCH /bikes/BIKE-01/status` (`free -> rented`) oraz `rented -> free` i potwierdza zmiany osobnymi żądaniami `GET`.
4. `test_unknown_bike_returns_404` — sprawdza `404` i pole `detail` dla `GET /bikes/UNKNOWN` oraz `PATCH /bikes/UNKNOWN/status`.
5. `test_invalid_status_value` — wysyła `{"status": "destroyed"}`, oczekuje `422` i potwierdza osobnym `GET`, że status `BIKE-01` pozostał `"free"`.
6. `test_pydantic_validation_errors_422` — sprawdza walidację Pydantic dla pustego body `{}` oraz `bike_id` poza zakresem `3..10` (`AB`, `BIKE-123456789`) bez zmiany stanu.
7. `test_rent_bike_in_service_should_fail` — próba wypożyczenia `BIKE-02` (`service -> rented`) zwraca `409`, a ponowny `GET` potwierdza status `"service"`.
8. `test_rent_already_rented_bike_should_fail` — ponowna próba wypożyczenia już wypożyczonego `BIKE-01` (`rented -> rented`) zwraca `409` bez zmiany stanu.

### Zautomatyzowane testy persystencji i cache (`tests/test_storage.py` — 8 testów)

1. `test_persistence_across_app_restarts` — zapis `rented` w `app1`, zamknięcie `TestClient`, start `app2` z tą samą bazą SQLite i nowym, pustym `MemoryRedis`; `GET /bikes/BIKE-01` zwraca `X-Cache: MISS` i `status: "rented"`, a `GET /bikes` potwierdza brak nadpisania przez `seed_initial_data()`.
2. `test_cache_aside_miss_then_hit` — pierwszy `GET` daje `X-Cache: MISS` i zapisuje klucz `lab2:test:bike-rental-service:bike:BIKE-01` z `TTL=45`; drugi `GET` daje `X-Cache: HIT`, zwraca identyczny JSON, a licznik wywołań `app.state.repository.get` przez `monkeypatch` wynosi `1`.
3. `test_cache_invalidation_after_update` — po `HIT` wywołanie `PATCH` usuwa klucz z cache, kolejny `GET` daje `X-Cache: MISS` ze statusem `"rented"`, a następny `X-Cache: HIT`.
4. `test_cache_failure_handling_bypass` — przy `fake_redis.down = True` zarówno `GET` (`X-Cache: BYPASS`), jak i `PATCH` (`200`) oraz kolejny `GET` (`X-Cache: BYPASS`, `"rented"`) działają w oparciu o SQLite.
5. `test_stale_cache_after_failed_invalidation` — wykazuje ograniczenie spójności: jeśli Redis jest niedostępny w momencie `PATCH`, zapis w SQLite jest zatwierdzony, ale stary wpis w cache pozostaje widoczny (`HIT: "free"`) po przywróceniu Redisa, podczas gdy nowa instancja z pustym cache odczytuje z SQLite stan `"rented"`.
6. `test_rejected_operation_rolls_back_and_keeps_cache` — próba `409` na rozgrzanym cache (`BIKE-02`) wycofuje transakcję w SQLite, nie usuwa poprawnego cache i pozostawia stan `"service"` w bazie także po restarcie.
7. `test_not_found_is_not_cached` — odpowiedź `404` dla `/bikes/UNKNOWN` nie trafia do Redis.
8. `test_readiness_endpoint` — weryfikuje `/ready`: `200 ok`, `200 degraded` przy wyłączonym Redis oraz `503 error` przy błędzie połączenia z SQLite.

### Scenariusze weryfikacji na uruchomionym procesie (`uvicorn`)

#### A. Eksperyment porównawczy: pamięć RAM (LAB1) vs trwała baza SQLite (LAB2) i tryb `BYPASS`

* **W pierwotnej wersji LAB1 (słownik w pamięci RAM):** po zmianie `BIKE-01` na `rented`, zatrzymaniu `uvicorn` (`Ctrl+C`) i ponownym starcie `GET /bikes/BIKE-01` zwracał `free`, ponieważ pamięć procesu została zwolniona przez system operacyjny, a start aplikacji odtwarzał słownik startowy.
* **W obecnej wersji LAB2 (SQLite, zweryfikowane bez działającego Redisa):**
  1. Stan początkowy: świeża baza SQLite (`BIKE-01: free`), brak działającego Redisa na `127.0.0.1:6379`.
  2. Żądanie 1 (`PATCH /bikes/BIKE-01/status` z `{"status": "rented"}`): odpowiedź `200 OK`, `status: "rented"` mimo błędu połączenia z Redisem w logu.
  3. Zatrzymanie i ponowne uruchomienie procesu `uvicorn`.
  4. Żądanie 2 (`GET /bikes/BIKE-01`): odpowiedź `200 OK`, nagłówek `X-Cache: BYPASS`, treść `{"id":"BIKE-01","model":"Veturilo Standard","status":"rented"}` — zmiana przetrwała restart procesu dzięki trwałemu zapisowi w SQLite.
  5. Żądanie 3 (`GET /ready`): odpowiedź `200 OK`, `{"service":"bike-rental-service","status":"degraded","database":"ok","cache":"down"}`.
  6. Przywrócenie stanu: `PATCH /bikes/BIKE-01/status` z `{"status": "free"}` lub usunięcie tymczasowego pliku bazy.

#### B. Ręczna procedura weryfikacji rzeczywistego Redisa (Docker)

> **Uwaga:** w trakcie automatycznego audytu środowiskowego w sesji bez uruchomionego daemona Docker Desktop zweryfikowano w pełni testy automatyczne (`MemoryRedis`) oraz realny proces `uvicorn` z SQLite i trybem `BYPASS`. Przed oddaniem etapu uruchom Docker Desktop i wykonaj poniższe kroki na rzeczywistym kontenerze `lab2-redis`:

1. **Przygotowanie (stan początkowy):** uruchom `docker run --name lab2-redis -p 127.0.0.1:6379:6379 -d redis:7-alpine`, ustaw `$env:CACHE_PREFIX='lab2:bike-rental-service'` i `$env:CACHE_TTL_SECONDS='60'`, uruchom `uvicorn app.main:app --port 8101`. Upewnij się, że `BIKE-01` ma status `free` i usuń ewentualny klucz `docker exec lab2-redis redis-cli DEL "lab2:bike-rental-service:bike:BIKE-01"`.
2. **Sprawdzenie `MISS -> HIT` i `TTL`:**
   * `curl.exe -i http://localhost:8101/bikes/BIKE-01` → oczekuj `200 OK` oraz nagłówka `X-Cache: MISS`.
   * `curl.exe -i http://localhost:8101/bikes/BIKE-01` → oczekuj `200 OK` oraz nagłówka `X-Cache: HIT`.
   * `docker exec lab2-redis redis-cli TTL "lab2:bike-rental-service:bike:BIKE-01"` → oczekuj wartości z przedziału `1..60`; po odczekaniu wygaśnięcia TTL kolejny `GET` zwróci `X-Cache: MISS`.
3. **Unieważnienie po zmianie w bazie:**
   * Po `HIT` wyślij `PATCH /bikes/BIKE-01/status` z `{"status": "rented"}` → oczekuj `200 OK`.
   * `curl.exe -i http://localhost:8101/bikes/BIKE-01` → oczekuj `200 OK`, `X-Cache: MISS` i `"status": "rented"`.
   * Zatrzymaj `uvicorn` (`Ctrl+C`), uruchom ponownie i ponów `GET /bikes/BIKE-01` → stan `"rented"` pozostaje zachowany w SQLite.
4. **Awaria i wznowienie Redis (`BYPASS`):**
   * `docker stop lab2-redis`
   * `GET /bikes/BIKE-01` → oczekuj `200 OK`, `X-Cache: BYPASS`; `PATCH /bikes/BIKE-01/status` z `{"status": "free"}` → oczekuj `200 OK` (zapis w SQLite mimo braku Redis).
   * `docker start lab2-redis` → po wznowieniu usługa wraca do pracy z cache (`MISS`, następnie `HIT`).
5. **Przywrócenie stanu:** `PATCH /bikes/BIKE-01/status` z `{"status": "free"}` oraz `docker exec lab2-redis redis-cli DEL "lab2:bike-rental-service:bike:BIKE-01"`.

---

## 8. Diagramy architektury i porównanie rozwiązań (LAB1 + LAB2)

### Diagramy architektury (LAB1)

#### Wariant A — Monolit
```text
Klient (aplikacja / curl)
  |
  | HTTP
  v
[ Jeden proces aplikacji ]
├── Moduł wypożyczeń rowerów ──(wywołanie w kodzie)──> Moduł płatności
├── Moduł użytkowników
└── Moduł powiadomień
  |
  v
[ Jedna wspólna baza danych ]
```

#### Wariant B — Modularny monolit
```text
Klient (aplikacja / curl)
  |
  | HTTP
  v
[ Jeden proces aplikacji ]
├── Granica modułu: Bike Rental  ──(wywołanie interfejsu modułu w kodzie)──> Moduł Payment
│   (własne schematy/logika rowerów)                                          (własna logika płatności)
└── Granica modułu: Users / Notifications
  |
  v
[ Jedna baza danych z logicznie rozdzielonymi schematami/tabelami ]
```

#### Wariant C — Mikrousługi
```text
Klient (aplikacja / curl)
  |
  | HTTP
  v
[ API Gateway / bezpośredni port usługi ]
  |
  +── HTTP (:8101) ──> [ Proces: Bike Rental Service ] ──> [ SQLite (app.db) + Redis cache ]
  |                             |
  |                             | HTTP (POST /payments/charge) lub kolejka zdarzeń
  |                             v
  +── HTTP (:8102) ──> [ Proces: Payment Service ]     ──> [ Własny magazyn: Payment DB ]
```

### Porównanie: pamięć procesu (LAB1) vs SQLite vs Redis (LAB2)

| Cecha | Pamięć procesu z LAB1 (`dict`) | SQLite (`app.db`) | Redis jako cache |
| :--- | :--- | :--- | :--- |
| **Rola** | Tymczasowy magazyn w RAM jednego procesu | Trwały zapis stanu rowerów (`bikes`) | Odtwarzalna kopia odczytu `GET /bikes/{bike_id}` |
| **Restart Uvicorna** | Wszystkie zmiany znikają | Plik na dysku pozostaje; stan jest zachowany | Osobny proces Redis może zachować wpis |
| **Brak danych** | Stan nieutworzony lub utracony po restarcie | Brak rekordu w bazie (`404 Not Found`) | `MISS` jest normalny — pobieramy z SQLite |
| **Główna trudność** | Utrata danych i brak współdzielenia | Schemat, transakcje, blokady przy zapisie | Nieaktualność danych, TTL, awarie sieciowe |

### Odpowiedzi na pytania z sekcji 6 LAB2

1. **Co zmieniło się dla klienta API, a co wewnątrz usługi?**
   Dla klienta kontrakt HTTP, ścieżki, identyfikatory (`BIKE-01`, `BIKE-02`), kody błędów (`404`, `409`, `422`) i struktura JSON pozostały identyczne (doszedł jedynie diagnostyczny nagłówek `X-Cache` i opcjonalny `/ready`). Wewnątrz usługi słownik w RAM zastąpiono warstwą repozytorium SQLAlchemy z bazą SQLite, transakcjami `commit`/`rollback` oraz adapterem `JsonCache` dla Redisa.
2. **Dlaczego baza i cache nie zmieniają automatycznie aplikacji w system mikroserwisowy?**
   Mikroserwisowość wyznacza podział odpowiedzialności biznesowych i niezależnie wdrażane usługi komunikujące się przez sieć. Pojedyncza aplikacja z własną bazą SQLite i Redisem to wciąż jedna usługa (lub pojedynczy monolit, jeśli zawierałaby wiele domen) — nie staje się systemem rozproszonym przez samo dodanie bazy i cache.
3. **Czy druga usługa powinna pisać do tych samych tabel?**
   Nie. Planowany `Payment Service` ma własne dane (portfele, cenniki, transakcje) i nie może zapisywać bezpośrednio do tabeli `bikes`. Bezpośredni zapis obcej usługi omijałby regułę biznesową i unieważnianie cache w `Bike Rental Service`.
4. **Jakie skutki ma awaria procesu aplikacji, Redis i bazy?**
   * *Awaria procesu aplikacji (`uvicorn`):* usługa przestaje odpowiadać na żądania HTTP, ale zapisane dane w SQLite i wpisy w Redis nie giną.
   * *Awaria Redis:* usługa działa dalej w trybie `BYPASS` (`/ready` zwraca `degraded` z kodem `200`), a odczyty i zapisy trafiają bezpośrednio do SQLite; pojawia się jedynie niewielki narzut timeoutu (`0.5` s) i ryzyko nieaktualnego cache po powrocie Redis, jeśli zawiodło `DEL`.
   * *Awaria bazy danych:* usługa nie może obsługiwać zapisów ani niebuforowanych odczytów (`/ready` zwraca `503`), a ewentualne przeterminowane dane w cache nie zastępują źródła prawdy.
5. **Jakie opóźnienie aktualizacji danych dopuszcza Twój odbiorca?**
   Przy wyświetlaniu opisu/statusu w podglądzie floty krótkie opóźnienie (maksymalnie do TTL = `60` s w razie awarii unieważnienia) jest akceptowalne, pod warunkiem że właściwa operacja wypożyczenia `PATCH /bikes/{bike_id}/status` zawsze sprawdza aktualny stan bezpośrednio w SQLite i zwraca `409 Conflict`, jeśli rower został już wypożyczony.
6. **Co wymaga sprawdzenia przy zmianie SQLite na PostgreSQL?**
   Należy dodać sterownik DBAPI (np. `psycopg`), zmienić `DATABASE_URL` oraz usunąć specyficzne dla SQLite argumenty (`check_same_thread=False`, `PRAGMA foreign_keys=ON;`), zweryfikować obsługę puli połączeń, blokad/poziomów izolacji transakcji (np. `SELECT ... FOR UPDATE` przy równoległych wypożyczeniach), migracje schematu (Alembic) oraz uruchomić pełny zestaw testów przeciw PostgreSQL.

<details>
<summary>Rozwiń: odpowiedzi na pytania z sekcji 6 LAB1 (porównanie architektur)</summary>

| Cecha | Monolit | Modularny monolit | Mikrousługi |
| :--- | :--- | :--- | :--- |
| Wdrażanie funkcji | Całość razem | Całość razem | Niezależne dla każdej usługi |
| Komunikacja | Wywołania funkcji w kodzie | Wywołania interfejsów w procesie | HTTP / RPC / komunikaty sieciowe |
| Liczba procesów | Jeden proces | Jeden proces | Wiele niezależnych procesów/kontenerów |
| Skutek awarii procesu | Może wyłączyć cały system | Może wyłączyć cały system | Wyłącza daną usługę (zależne wymagają obsługi błędów) |
| Własność danych | Wspólna baza | Zwykle wspólna baza, logiczny podział | Osobny magazyn dla każdej usługi |

1. **Dlaczego ta usługa może być mikroserwisem?** Ma jasno wyznaczoną granicę biznesową (zarządzanie dostępnością rowerów), własną bazę i cache, niezależny kontrakt HTTP/REST i działa jako osobny proces ASGI na własnym porcie (`8101`).
2. **Dlaczego nie jest tylko klasą albo modułem?** Jest samodzielną aplikacją sieciową z własnym cyklem życia (`lifespan`), portem HTTP, niezależnym repozytorium oraz możliwością osobnego restartu i konteneryzacji (`Dockerfile`).
3. **Jak wyglądałby system jako monolit?** Zarówno wypożyczenia, jak i płatności oraz konta działałyby w jednym procesie i jednej bazie, a zwrot roweru wywoływałby `payment_service.charge(...)` bezpośrednio w kodzie.
4. **Co zmieniłoby się po podzieleniu go na mikroserwisy?** Każda usługa zyskałaby osobny proces, bazę i wdrożenie, a zamiast wywołań w pamięci pojawiłyby się wywołania sieciowe (`POST /payments/charge`) lub kolejki zdarzeń bez wspólnych transakcji DB.
5. **Jakie koszty wprowadza komunikacja sieciowa?** Opóźnienia TCP/HTTP i serializacji, ryzyko niedostępności odbiorcy, potrzebę timeoutów, ponowień (retry), Outboxa oraz wyższą złożoność testów i utrzymania.
6. **Czy w tym przypadku mikroserwisy są rzeczywiście uzasadnione?** Dla małego prototypu o jednym zasobie wystarczyłby modularny monolit, lecz przy rozwoju systemu miejskiego wydzielenie wypożyczeń (wysoka dostępność i niskie opóźnienia) od rozliczeń (inna dynamika zmian, bezpieczeństwo, przetwarzanie asynchroniczne) ma praktyczne uzasadnienie.

</details>

---

## 9. Wykorzystanie oficjalnej dokumentacji (EK_03)

1. **SQLAlchemy 2.0 — sesje i transakcje (`Session`, `session.begin()`)**
   * *Źródło:* [SQLAlchemy 2.0 — Session Basics](https://docs.sqlalchemy.org/en/20/orm/session_basics.html)
   * *Problem:* bezpieczne zarządzanie cyklem życia sesji na żądanie oraz zapewnienie atomowego zatwierdzania (`COMMIT`) i wycofywania (`ROLLBACK`) przy naruszeniu reguł biznesowych bez częściowego zapisu.
   * *Zastosowanie:* fabryka sesji `sessionmaker(autocommit=False, autoflush=False, bind=engine)` w `app/database.py` oraz blok `with self.session_factory() as session:` + `with session.begin():` w `BikeRepository` (`app/repository.py`).
   * *Sposób weryfikacji:* testy `test_persistence_across_app_restarts` oraz `test_rejected_operation_rolls_back_and_keeps_cache` potwierdzające zapis między restartami i brak zmian w bazie po wyjątku `409`.

2. **redis-py — konfiguracja klienta i obsługa błędów połączenia**
   * *Źródło:* [redis-py — Connect to Redis](https://redis.io/docs/latest/develop/clients/redis-py/connect/)
   * *Problem:* zapobieganie długiemu blokowaniu endpointów HTTP lub awarii zapisu w bazie, gdy serwer Redis jest niedostępny.
   * *Zastosowanie:* parametry `socket_connect_timeout=0.5`, `socket_timeout=0.5`, `retry=Retry(NoBackoff(), 0)` w `_build_redis_client()` (`app/main.py`) oraz obsługa wyjątków w `JsonCache` (`app/cache.py`) zwracająca `BYPASS` dla odczytu i nieprzerywająca odpowiedzi po `PATCH`.
   * *Sposób weryfikacji:* testy `test_cache_failure_handling_bypass`, `test_stale_cache_after_failed_invalidation` oraz uruchomienie `uvicorn` bez uruchomionego Redisa.

3. **FastAPI — walidacja wejścia, obsługa błędów i testowanie zależności (`lifespan`, `TestClient`)**
   * *Źródła:* [FastAPI — Request Body](https://fastapi.tiangolo.com/tutorial/body/), [FastAPI — Handling Errors](https://fastapi.tiangolo.com/tutorial/handling-errors/), [FastAPI — Testing Dependencies](https://fastapi.tiangolo.com/advanced/testing-dependencies/)
   * *Problem:* utrzymanie kontraktu JSON (`404`, `409`, `422`), uruchomienie cyklu życia `lifespan` oraz izolacja bazy i cache pomiędzy testami bez użycia Dockera.
   * *Zastosowanie:* `Path(min_length=3, max_length=10)` i `HTTPException` w `app/main.py`, modele `BikeSchema` / `UpdateStatusSchema` w `app/models.py` oraz parametry `create_app(database_url=..., redis_client=...)` wstrzykiwane w fixture `tests/test_bikes.py` i `tests/test_storage.py`.
   * *Sposób weryfikacji:* `pytest -v` (`16` niezależnych testów przechodzących w dowolnej kolejności).

---

## 10. Ograniczenia rozwiązania i spójności

* **Brak atomowości między SQLite a Redis (`stale cache`):** zatwierdzenie transakcji w SQLite i `DEL` w Redis nie są wspólną transakcją. Jeśli Redis ulegnie awarii pomiędzy zatwierdzeniem zapisu a unieważnieniem klucza, stary wpis w cache może być zwracany maksymalnie do końca TTL (`60` s), co potwierdza test `test_stale_cache_after_failed_invalidation`.
* **Wyścig przy równoległym odczycie i zapisie:** prosty wzorzec cache-aside może zapisać w cache nieaktualną wartość odczytaną tuż przed równoległym `COMMIT` innego żądania.
* **Współbieżność i migracje SQLite:** SQLite jest odpowiedni do lokalnego etapu rozwojowego, ale nie jest przeznaczony do wysokowspółbieżnych zapisów z wielu replik; ponadto `Base.metadata.create_all()` tworzy nowe tabele, ale nie migruje zmian kolumn w istniejącym pliku `app.db`.
* **Brak uwierzytelniania i integracji z drugą usługą:** API nie rozróżnia jeszcze ról klienta i serwisanta, a `Payment Service` pozostaje na etapie projektu kontraktu.
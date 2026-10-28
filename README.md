# Bike Rental Service (Usługa Wypożyczalni Rowerów)

Projekt pierwszej mikrousługi systemu wypożyczalni rowerów miejskich, zrealizowany w ramach przedmiotu **Projektowanie aplikacji webowych opartych o mikrousługi** (**LAB1 — Od problemu do własnej mikrousługi**, z zachowaną warstwą persystencji SQLite i cache Redis z LAB2) w technologii **Python + FastAPI**.

---

## 1. Opis problemu i odpowiedzialność usługi (Bounded Context)

System wspiera wypożyczanie rowerów miejskich. Złożony system miejski podzielono na mniejsze obszary odpowiedzialności; pierwszą wydzieloną i zaimplementowaną usługą jest **`Bike Rental Service`**, zarządzająca flotą rowerów oraz zmianą ich dostępności.

### Granica odpowiedzialności `Bike Rental Service`

* **Usługa odpowiada za:**
  * Przechowywanie listy rowerów, ich modeli oraz aktualnego statusu (`free`, `rented`, `service`).
  * Egzekwowanie reguł biznesowych przejść stanów przed każdą zmianą danych.
  * Udostępnianie interfejsu HTTP/REST do odczytu stanu floty oraz realizacji wypożyczenia, zwrotu i przekazania roweru do serwisu.
* **Usługa NIE odpowiada za:**
  * Naliczanie opłat minutowych, obsługę taryf, sald i płatności (odpowiedzialność planowanego `Payment Service`).
  * Konta użytkowników, logowanie, autoryzację i weryfikację tożsamości.
  * Śledzenie współrzędnych GPS pojazdów w czasie rzeczywistym oraz wysyłanie powiadomień.

### Kto może zmieniać poszczególne dane i dlaczego wynika to z odpowiedzialności biznesowej

* **Dane rowerów (`id`, `model`, `status`):** wyłącznym właścicielem zapisu tych danych jest `Bike Rental Service`. W docelowym systemie:
  * **Klient (poprzez aplikację mobilną)** inicjuje wypożyczenie (`free -> rented`) oraz zwrot (`rented -> free`).
  * **Operator / serwisant** oznacza rower jako niesprawny (`free -> service`, `rented -> service`) oraz przywraca go po naprawie (`service -> free`).
* **Dane rozliczeniowe (portfele, cenniki, transakcje):** wyłącznym właścicielem jest planowany `Payment Service` — `Bike Rental Service` nie ma bezpośredniego dostępu do jego bazy ani tabel.
* **Uzasadnienie podziału:** granice usług wynikają z **odpowiedzialności biznesowej (Bounded Context)**, a nie z rozbicia pojedynczych tabel bazy danych na osobne serwisy. W kontekście wypożyczalni „rower” oznacza pojazd posiadający stan blokady przed równoczesnym wypożyczeniem; w kontekście płatności istotne są wyłącznie czas przejazdu i identyfikator transakcji. Wydzielenie osobnego mikroserwisu np. dla samego modelu roweru i osobnego dla jego statusu wymusiłoby zbędne wywołania sieciowe przy każdej próbie wypożyczenia.

---

## 2. Podział systemu na usługi, pojęcia domeny i kontrakt komunikacji

### Planowane usługi systemu

| Usługa | Odpowiedzialność biznesowa | Własne dane | Operacje API | Informacje potrzebne od innej usługi |
| :--- | :--- | :--- | :--- | :--- |
| **Bike Rental Service** (LAB1 — zaimplementowana) | Zarządzanie stanem rowerów i regułą ich wypożyczeń. | Lista rowerów (`id`, `model`, `status`). | `GET /health`, `GET /bikes`, `GET /bikes/{bike_id}`, `PATCH /bikes/{bike_id}/status`. | Brak — usługa w pełni autonomiczna przy weryfikacji własnej reguły biznesowej. |
| **Payment Service** (Planowana na kolejne etapy) | Rozliczanie przejazdów, cenniki i obciążanie kont użytkowników. | Konta/portfele użytkowników, cenniki, historia transakcji. | `POST /payments/charge`, odczyt historii transakcji. | Identyfikator użytkownika, identyfikator roweru i czas trwania wypożyczenia przekazane przez `Bike Rental Service`. |

### Słownik pojęć domeny

1. **Bike (Rower):** podstawowy zasób domenowy identyfikowany unikalnym kodem tekstowym (np. `BIKE-01`, długość 3–10 znaków), posiadający nazwę modelu oraz aktualny status.
2. **Status:** stan określający dostępność roweru w flocie: `free` (wolny, gotowy do wypożyczenia), `rented` (aktualnie wypożyczony przez użytkownika) lub `service` (wyłączony z użytku, w naprawie).
3. **Rental (Wypożyczenie):** zmiana stanu roweru z `free` na `rented`, blokująca możliwość wypożyczenia go przez kolejnego użytkownika.
4. **Maintenance / Service (Serwis):** wyłączenie uszkodzonego pojazdu z ruchu (`service`), uniemożliwiające jego wypożyczenie do czasu przywrócenia stanu `free`.

### Szkic przyszłego kontraktu komunikacji między usługami (HTTP)

Po zakończeniu jazdy (`rented -> free`) w docelowym systemie `Bike Rental Service` (nadawca) wywoła `Payment Service` (odbiorca) w celu naliczenia opłaty *(kontrakt projektowy — niezaimplementowany w kodzie LAB1)*:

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
* **Zachowanie przy niedostępności odbiorcy:** zwrócenie roweru w `Bike Rental Service` nie może zostać zablokowane przez awarię płatności — usługa zapisze zdarzenie zakończenia przejazdu lokalnie (wzorzec Outbox) i ponowi rozliczenie asynchronicznie przez kolejkę wiadomości (np. RabbitMQ) po przywróceniu dostępności `Payment Service`.

---

## 3. Diagramy architektury i porównanie architektur

### Wariant A — Monolit

```text
Klient (aplikacja / curl)
  |
  | HTTP
  v
[ Jeden proces aplikacji ]
├── Moduł wypożyczeń rowerów   <-- wywołanie w kodzie --+
├── Moduł płatności            <-- wywołanie w kodzie --+
├── Moduł użytkowników
└── Moduł powiadomień
  |
  v
[ Jedna wspólna baza danych ]
```

### Wariant B — Modularny monolit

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

### Wariant C — Mikrousługi

```text
Klient (aplikacja / curl)
  |
  | HTTP
  v
[ API Gateway / bezpośredni port usługi ]
  |
  +── HTTP (:8101) ──> [ Proces: Bike Rental Service ] ──> [ Własny magazyn: Bike DB (+ opcjonalny cache) ]
  |                             |
  |                             | HTTP (POST /payments/charge) lub kolejka zdarzeń
  |                             v
  +── HTTP (:8102) ──> [ Proces: Payment Service ]     ──> [ Własny magazyn: Payment DB ]
```

### Porównanie architektur (odpowiedzi na pytania z sekcji 6 LAB1)

| Cecha | Monolit | Modularny monolit | Mikrousługi |
| :--- | :--- | :--- | :--- |
| Wdrażanie funkcji | Całość razem | Całość razem | Niezależne dla każdej usługi |
| Komunikacja | Wywołania funkcji w kodzie | Wywołania interfejsów w procesie | HTTP / RPC / komunikaty sieciowe |
| Liczba procesów | Jeden proces | Jeden proces | Wiele niezależnych procesów/kontenerów |
| Skutek awarii procesu | Może wyłączyć cały system | Może wyłączyć cały system | Wyłącza daną usługę (zależne wymagają obsługi błędów) |
| Własność danych | Wspólna baza | Zwykle wspólna baza, logiczny podział | Osobny magazyn dla każdej usługi |

1. **Dlaczego ta usługa może być mikroserwisem?**
   `Bike Rental Service` posiada jasno wyznaczoną, spójną granicę biznesową (zarządzanie dostępnością i wypożyczeniami rowerów), własny model danych, niezależny kontrakt HTTP/REST oraz działa jako samodzielny proces uruchamiany przez serwer ASGI (`Uvicorn`) na własnym porcie (`8101`), bez współdzielenia pamięci lub tabel z innymi usługami.
2. **Dlaczego nie jest tylko klasą albo modułem?**
   Klasa lub moduł działają wyłącznie wewnątrz pamięci jednej aplikacji i komunikują się przez bezpośrednie wywołania metod w języku Python. `Bike Rental Service` jest osobną aplikacją sieciową z własnym cyklem życia (`lifespan`), własnymi zależnościami, osobnym portem HTTP i możliwością niezależnego restartu oraz wdrożenia (np. w osobnym kontenerze Docker).
3. **Jak wyglądałby system jako monolit?**
   Zarówno obsługa rowerów, jak i płatności oraz kont użytkowników działałyby w jednym procesie FastAPI i korzystały z jednej bazy danych. Zwrot roweru wywoływałby metodę `payment_service.charge(...)` bezpośrednio w kodzie zamiast wysyłania żądania HTTP lub zdarzenia do brokera.
4. **Co zmieniłoby się po podzieleniu go na mikroserwisy?**
   Każda usługa zyskałaby osobny proces, port, niezależny cykl wdrożenia i własne dane. Zamiast wywołań funkcji w pamięci pojawiłaby się komunikacja sieciowa (np. `POST /payments/charge`), konieczność jawnego zdefiniowania kontraktów API, niezależna obsługa błędów i brak wspólnych transakcji bazodanowych między usługami.
5. **Jakie koszty wprowadza komunikacja sieciowa?**
   Komunikacja przez sieć wprowadza wyższe opóźnienia (narzut TCP/HTTP i serializacji JSON), ryzyko czasowej niedostępności odbiorcy lub utraty pakietów, konieczność ustawiania timeoutów, mechanizmów ponowień (retry) i obsługi częściowych awarii oraz większą złożoność testowania i utrzymania wielu procesów.
6. **Czy w tym przypadku mikroserwisy są rzeczywiście uzasadnione?**
   Dla tak prostego systemu edukacyjnego o pojedynczym zasobie w praktyce produkcyjnej na starcie często lepszy i prostszy w utrzymaniu byłby modularny monolit. Wydzielenie `Bike Rental Service` i `Payment Service` staje się uzasadnione w miarę rozwoju systemu miejskiego — operacje wypożyczeń wymagają dużej dostępności i niskich opóźnień przy blokowaniu pojazdów, podczas gdy rozliczenia finansowe mają inną dynamikę zmian, inne wymagania bezpieczeństwa oraz mogą być przetwarzane asynchronicznie.

---

## 4. Reguła biznesowa

**Roweru o statusie `service` (w naprawie) ani `rented` (już wypożyczony) nie można wypożyczyć.**

* **Dozwolone operacje:**
  * `free -> rented` (`200 OK`) — użytkownik wypożycza dostępny rower.
  * `rented -> free` (`200 OK`) — zwrot roweru po zakończeniu jazdy.
  * `free -> service` oraz `service -> free` (`200 OK`) — wyłączenie roweru do naprawy i przywrócenie go po serwisie.
* **Niedozwolone operacje:**
  * `service -> rented` (`409 Conflict`) — próba wypożyczenia roweru zablokowanego w naprawie.
  * `rented -> rented` (`409 Conflict`) — próba ponownego wypożyczenia roweru już zajętego przez innego użytkownika.
* **Brak częściowego zapisu:** wszystkie warunki walidacji (`422`), istnienia zasobu (`404`) oraz reguły biznesowej (`409`) są sprawdzane **przed modyfikacją stanu** (a w warstwie bazodanowej wewnątrz transakcji z wycofaniem przy wyjątku), dzięki czemu odrzucona operacja pozostawia stan danych nienaruszony.

---

## 5. Kontrakt API i obsługa błędów

### Wykaz endpointów

| Metoda | Ścieżka | Opis | Sukces | Możliwe błędy |
| :--- | :--- | :--- | :--- | :--- |
| `GET` | `/health` | Sprawdzenie działania usługi (bez danych domenowych) | `200 OK` | — |
| `GET` | `/bikes` | Pobranie listy wszystkich rowerów (`[]` gdy brak danych) | `200 OK` | — |
| `GET` | `/bikes/{bike_id}` | Pobranie szczegółów jednego roweru (`bike_id`: `str`, 3–10 znaków) | `200 OK` | `404`, `422` |
| `PATCH` | `/bikes/{bike_id}/status` | Zmiana statusu roweru (`bike_id`: `str`, 3–10 znaków; body: `status`) | `200 OK` | `404`, `409`, `422` |

### Pola i typy modeli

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

#### 2. `GET /bikes` -> `200 OK`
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
*(Gdy w magazynie nie ma żadnych rowerów, endpoint zwraca `200 OK` oraz pustą tablicę `[]`, w odróżnieniu od `404 Not Found` dla pojedynczego nieistniejącego zasobu.)*

#### 3. `GET /bikes/BIKE-01` -> `200 OK`
```json
{
  "id": "BIKE-01",
  "model": "Veturilo Standard",
  "status": "free"
}
```

#### 4. `PATCH /bikes/BIKE-01/status`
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

* **`404 Not Found`** — zasób o podanym `bike_id` nie istnieje w magazynie (rozróżnia brakujący konkretny element od pustej listy `200 []`).
  ```json
  {
    "detail": "Nie znaleziono roweru o podanym ID."
  }
  ```
* **`409 Conflict`** — żądanie ma poprawną składnię i dotyczy istniejącego zasobu, ale narusza regułę biznesową w aktualnym stanie roweru (np. `service -> rented` lub `rented -> rented`).
  ```json
  {
    "detail": "Nie można wypożyczyć roweru, który aktualnie znajduje się w naprawie (status: service)."
  }
  ```
* **`422 Unprocessable Entity`** — żądanie zawiera niepoprawne dane wejściowe i nie może zostać przetworzone. W API występują **dwa formaty odpowiedzi `422`**:
  1. Błąd wartości statusu sprawdzany jawnie przez `HTTPException` (`status` spoza listy `["free", "rented", "service"]`):
     ```json
     {
       "detail": "Nieprawidłowy status. Dozwolone to: ['free', 'rented', 'service']"
     }
     ```
  2. Automatyczna walidacja schematu FastAPI/Pydantic (brakujące pole `status`, zły typ JSON albo `bike_id` krótsze niż 3 / dłuższe niż 10 znaków) — w polu `detail` zwracana jest lista obiektów błędów:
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

## 6. Instrukcja uruchomienia i testów

Polecenia przeznaczone dla PowerShella na systemie Windows (Python 3.12+):

### Uruchomienie aplikacji lokalnie

```powershell
# 1. Utworzenie środowiska wirtualnego
python -m venv .venv

# 2. Instalacja zależności
.\.venv\Scripts\python.exe -m pip install -r requirements.txt

# 3. Uruchomienie serwera ASGI Uvicorn na porcie 8101
.\.venv\Scripts\python.exe -m uvicorn app.main:app --reload --port 8101
```

* Adres usługi: `http://localhost:8101`
* Dokumentacja interaktywna Swagger UI: `http://localhost:8101/docs`
* Sprawdzenie stanu zdrowia: `Invoke-RestMethod http://localhost:8101/health`

### Uruchomienie testów automatycznych

```powershell
.\.venv\Scripts\python.exe -m pytest -v
```

Każdy test korzysta z funkcji fabrykującej `create_app(...)` oraz izolowanej bazy tymczasowej (`tmp_path`) i pamięciowej atrapy `MemoryRedis`, dzięki czemu testy są całkowicie niezależne od siebie i od kolejności uruchomienia.

---

## 7. Testy i weryfikacja działania

### Zautomatyzowane testy API (`tests/test_bikes.py`)

Plik `tests/test_bikes.py` zawiera 8 niezależnych testów pokrywających wszystkie scenariusze LAB1:

1. `test_health_check` — sprawdza `GET /health` (`200` oraz `{"status": "ok", "service": "bike-rental-service"}`).
2. `test_get_all_bikes_and_single_bike` — sprawdza `GET /bikes` (`200`, 2 rekordy startowe) i `GET /bikes/BIKE-01` (`200`, wszystkie pola).
3. `test_rent_and_return_bike_success` — wykonuje `PATCH /bikes/BIKE-01/status` (`free -> rented`) oraz `rented -> free` i potwierdza zmiany osobnymi żądaniami `GET`.
4. `test_unknown_bike_returns_404` — sprawdza `404` i pole `detail` zarówno przy `GET /bikes/UNKNOWN`, jak i `PATCH /bikes/UNKNOWN/status`.
5. `test_invalid_status_value` — wysyła `{"status": "destroyed"}`, oczekuje `422` i potwierdza osobnym `GET`, że status `BIKE-01` pozostał `"free"`.
6. `test_pydantic_validation_errors_422` — sprawdza walidację Pydantic dla pustego body `{}` oraz długości `bike_id` poza zakresem `3..10` (`AB`, `BIKE-123456789`), weryfikując listę `detail` i brak zmiany stanu.
7. `test_rent_bike_in_service_should_fail` — próba wypożyczenia `BIKE-02` (`service -> rented`) zwraca `409`, a ponowny `GET` potwierdza status `"service"`.
8. `test_rent_already_rented_bike_should_fail` — ponowna próba wypożyczenia już wypożyczonego `BIKE-01` (`rented -> rented`) zwraca `409` bez zmiany stanu.

Dodatkowo w `tests/test_storage.py` znajdują się 4 testy warstwy persystencji i cache z etapu LAB2 (trwałość po restarcie instancji, `MISS -> HIT` z licznikiem zapytań do repozytorium, unieważnienie cache po `PATCH` oraz `BYPASS` przy awarii Redis).

### Scenariusze weryfikacji HTTP i eksperyment z restartem

#### Eksperyment z restartem procesu (etap LAB1 — magazyn w pamięci RAM)

1. W pierwotnej wersji LAB1 (magazyn jako słownik w pamięci procesu) zmieniono status roweru `BIKE-01` z `free` na `rented` żądaniem `PATCH /bikes/BIKE-01/status` i potwierdzono zmianę osobnym żądaniem `GET /bikes/BIKE-01`.
2. Proces serwera `Uvicorn` zatrzymano w terminalu kombinacją `Ctrl + C`.
3. Po ponownym uruchomieniu serwera żądanie `GET /bikes/BIKE-01` zwróciło z powrotem stan początkowy `free`.
4. **Wyjaśnienie:** w wersji LAB1 dane przechowywano w słowniku utworzonym w pamięci RAM jednego procesu aplikacji (`create_app()`). Pomiędzy kolejnymi żądaniami HTTP ten sam proces pozostawał aktywny, więc zmiany były widoczne. Zatrzymanie procesu powodowało zwolnienie pamięci przez system operacyjny, a ponowny start odtwarzał słownik startowy.

> **Uwaga dotycząca aktualnego stanu repozytorium:** w ramach późniejszych prac (LAB2) magazyn danych w aplikacji został już przeniesiony ze słownika w pamięci do trwałej bazy SQLite (`app/database.py`, `app/repository.py`) z warstwą cache Redis (`app/cache.py`), przy zachowaniu pełnego kontraktu API i reguł biznesowych z LAB1.

#### Ręczne scenariusze HTTP (sprawdzane na porcie `8101`)

* **Scenariusz 1 — `/health`:**
  * *Stan początkowy:* uruchomiona usługa na porcie `8101`.
  * *Żądanie:* `curl.exe -i http://localhost:8101/health`
  * *Oczekiwany i rzeczywisty wynik:* `200 OK`, `{"status":"ok","service":"bike-rental-service"}`.
  * *Przywrócenie stanu:* brak zmian (operacja tylko do odczytu).
* **Scenariusz 2 — brakujący zasób (`404`):**
  * *Stan początkowy:* w bazie istnieją `BIKE-01` i `BIKE-02`.
  * *Żądanie:* `curl.exe -i http://localhost:8101/bikes/UNKNOWN`
  * *Oczekiwany i rzeczywisty wynik:* `404 Not Found`, `{"detail":"Nie znaleziono roweru o podanym ID."}`.
  * *Przywrócenie stanu:* brak zmian.
* **Scenariusz 3 — zapis i weryfikacja reguły (`409`):**
  * *Stan początkowy:* `BIKE-01` ma status `free`, `BIKE-02` ma status `service`.
  * *Żądanie A:* `PATCH /bikes/BIKE-02/status` z body `{"status": "rented"}` -> `409 Conflict`, status `BIKE-02` nadal `service`.
  * *Żądanie B:* `PATCH /bikes/BIKE-01/status` z body `{"status": "rented"}` -> `200 OK`, osobny `GET /bikes/BIKE-01` zwraca `status: "rented"`.
  * *Przywrócenie stanu:* `PATCH /bikes/BIKE-01/status` z body `{"status": "free"}`.

---

## 8. Wykorzystanie oficjalnej dokumentacji (EK_03)

1. **Walidacja parametrów ścieżki (`Path`) oraz modeli żądań w FastAPI / Pydantic**
   * *Źródło:* [FastAPI — Path Parameters and Numeric Validations](https://fastapi.tiangolo.com/tutorial/path-params-numeric-validations/) oraz [FastAPI — Request Body](https://fastapi.tiangolo.com/tutorial/body/)
   * *Problem:* wymuszenie długości identyfikatora roweru (`3..10` znaków) na wejściu endpointów `/bikes/{bike_id}` i `/bikes/{bike_id}/status` oraz walidacja ciała żądania `PATCH`.
   * *Zastosowanie:* użycie `Path(min_length=3, max_length=10)` w `app/main.py` oraz modeli Pydantic `BikeSchema` i `UpdateStatusSchema` w `app/models.py`.
   * *Sposób weryfikacji:* test automatyczny `test_pydantic_validation_errors_422` sprawdzający odrzucenie ID `"AB"` i `"BIKE-123456789"` oraz pustego JSON `{}` kodem `422` bez modyfikacji stanu zasobu.

2. **Obsługa błędów HTTP (`HTTPException`) w FastAPI**
   * *Źródło:* [FastAPI — Handling Errors](https://fastapi.tiangolo.com/tutorial/handling-errors/)
   * *Problem:* rozróżnienie braku zasobu (`404`), naruszenia reguły biznesowej (`409`) oraz nieobsługiwanej wartości statusu (`422`) z czytelnym komunikatem JSON.
   * *Zastosowanie:* rzucanie `HTTPException` z odpowiednimi kodami i komunikatem `detail` w endpointach `get_bike_by_id` i `update_bike_status` w `app/main.py` przed zapisem zmian.
   * *Sposób weryfikacji:* testy automatyczne `test_unknown_bike_returns_404`, `test_invalid_status_value`, `test_rent_bike_in_service_should_fail` i `test_rent_already_rented_bike_should_fail` wraz z ponownym `GET` potwierdzającym brak zmiany stanu.

3. **Testowanie aplikacji z cyklem życia `lifespan` (`TestClient`)**
   * *Źródło:* [FastAPI — Testing](https://fastapi.tiangolo.com/tutorial/testing/) oraz [FastAPI — Lifespan Events](https://fastapi.tiangolo.com/advanced/events/)
   * *Problem:* uruchomienie zdarzeń inicjalizujących i czyszczących w `create_app()` podczas testów oraz izolacja każdego testu.
   * *Zastosowanie:* utworzenie fixture `client` w `tests/test_bikes.py` z użyciem menedżera kontekstu `with TestClient(app) as test_client:` oraz osobnego pliku bazy w `tmp_path`.
   * *Sposób weryfikacji:* uruchomienie `pytest -v` i sprawdzenie, że wszystkie testy przechodzą niezależnie od kolejności.

---

## 9. Ograniczenia rozwiązania

* **Brak uwierzytelniania i autoryzacji:** API nie rozróżnia ról klienta i serwisanta — dowolny wywołujący może zmienić status roweru na `service` lub `free`.
* **Brak integracji z drugą usługą:** `Payment Service` istnieje wyłącznie jako projekt odpowiedzialności i kontraktu HTTP w dokumentacji; zakończenie wypożyczenia nie nalicza jeszcze opłat.
* **Brak endpointu tworzenia/usuwania rowerów (`POST` / `DELETE`):** flota rowerów ogranicza się do dwóch rekordów inicjalizowanych przy starcie (`BIKE-01`, `BIKE-02`), z możliwością zmiany ich statusu przez `PATCH`.
* **Ograniczenia wariantu LAB1 vs zachowanej warstwy LAB2:** w czystym modelu pamięciowym (LAB1) dane giną po restarcie i dwie instancje na różnych portach nie dzielą stanu; w zachowanej warstwie LAB2 zapis trwały odbywa się lokalnie w pojedynczym pliku SQLite (`app.db`), a ewentualna niedostępność Redis podczas unieważniania klucza może pozostawić nieaktualny wpis w cache do końca czasu TTL (`60` s).

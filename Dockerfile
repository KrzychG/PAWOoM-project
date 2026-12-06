FROM python:3.12-slim

ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1

WORKDIR /workspace

# Kopiujemy wymagania i instalujemy pakiety
COPY requirements.txt .
RUN pip install --no-cache-dir -r requirements.txt

# Kopiujemy kod aplikacji
COPY ./app ./app
COPY ./shared ./shared

# katalog danych dla trwalej bazy sqlite i uzytkownik bez roota
RUN mkdir -p /data && adduser --disabled-password --gecos "" appuser && chown -R appuser:appuser /workspace /data
USER appuser

# Domyślny port dla FastAPI
EXPOSE 8101

# Uruchomienie aplikacji za pomocą uvicorn factory
CMD ["uvicorn", "app.main:create_app", "--factory", "--host", "0.0.0.0", "--port", "8101"]

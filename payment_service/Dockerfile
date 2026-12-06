FROM python:3.12-slim

ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1

WORKDIR /workspace

# najpierw instalacja zaleznosci zeby wykorzystac cache warstw
COPY requirements.txt ./
RUN pip install --no-cache-dir -r requirements.txt

COPY ./shared ./shared
COPY ./payment_service ./payment_service

# uruchomienie uslugi platnosci bez uprawnien administratora
RUN adduser --disabled-password --gecos "" appuser && chown -R appuser:appuser /workspace
USER appuser

EXPOSE 8102

CMD ["python", "-m", "uvicorn", "payment_service.app.main:app", "--host", "0.0.0.0", "--port", "8102"]

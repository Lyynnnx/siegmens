FROM python:3.12-slim

WORKDIR /app

ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    PYTHONPATH=/app \
    PROXY_HOST=0.0.0.0 \
    PROXY_PORT=8080 \
    CONTROLLER_URL=http://127.0.0.1:6000 \
    WATCHDOG_ENABLED=1 \
    WATCHDOG_INTERVAL_SECONDS=1.0

COPY requirements.txt /app/safety_proxy/requirements.txt
RUN pip install --no-cache-dir -r /app/safety_proxy/requirements.txt

COPY . /app/safety_proxy

EXPOSE 8080

CMD ["python", "-m", "safety_proxy.app"]

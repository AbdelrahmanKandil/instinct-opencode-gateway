FROM python:3.12-slim

ENV PYTHONUNBUFFERED=1 \
    PYTHONDONTWRITEBYTECODE=1 \
    PIP_NO_CACHE_DIR=1 \
    TG_SESSION=/app/state/instnict.session

WORKDIR /app

RUN pip install --no-cache-dir \
    "telethon>=1.36" \
    "python-dotenv>=1.0" \
    "starlette>=0.37" \
    "uvicorn>=0.30"

COPY instnict_gateway ./instnict_gateway

RUN useradd --create-home --uid 10001 gateway \
    && mkdir -p /app/state \
    && chown -R gateway:gateway /app

USER gateway

EXPOSE 8788

HEALTHCHECK --interval=30s --timeout=5s --start-period=20s --retries=3 \
    CMD python -c "import urllib.request; urllib.request.urlopen('http://127.0.0.1:8788/health', timeout=3)"

CMD ["python", "-m", "instnict_gateway"]

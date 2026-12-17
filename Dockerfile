FROM python:3.12-slim

ENV PYTHONDONTWRITEBYTECODE=1 PYTHONUNBUFFERED=1 PTB_TIMEDELTA=1 \
    DB_PATH=/data/iconbot.db ASSETS_DIR=/app/assets CAMP_FILE=/app/camp.toml

WORKDIR /app
COPY requirements.txt .
RUN pip install --no-cache-dir --require-hashes -r requirements.txt

RUN useradd --create-home --uid 10001 camp && mkdir /data && chown camp /data
COPY iconbot ./iconbot
COPY camp.toml ./
COPY assets ./assets

USER camp
VOLUME /data
HEALTHCHECK --interval=60s --timeout=10s --start-period=60s --retries=3 CMD ["python", "-m", "iconbot", "health"]
CMD ["python", "-m", "iconbot", "run"]

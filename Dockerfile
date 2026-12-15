# smsgw: SMS gateway for USB modems (https://github.com/gaep90/sms-gateway)
FROM python:3.12-slim

ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    SMSGW_DB=/data/smsgw.db \
    SMSGW_HOST=0.0.0.0 \
    SMSGW_PORT=8080

WORKDIR /app
COPY pyproject.toml README.md LICENSE ./
COPY src ./src
RUN pip install --no-cache-dir . \
    && rm -rf /app/src /app/build \
    && useradd --system --uid 10001 --home-dir /data --no-create-home --groups dialout smsgw \
    && mkdir /data && chown smsgw:smsgw /data

USER smsgw
VOLUME /data
EXPOSE 8080

# Healthy when the HTTP service answers (401 without a token is an answer)
HEALTHCHECK --interval=30s --timeout=5s --start-period=20s --retries=3 \
    CMD ["python", "-c", "import sys, urllib.request, urllib.error\ntry:\n    urllib.request.urlopen('http://127.0.0.1:8080/messages', timeout=4)\nexcept urllib.error.HTTPError as exc:\n    sys.exit(0 if exc.code < 500 else 1)\nexcept Exception:\n    sys.exit(1)"]

ENTRYPOINT ["smsgw"]
CMD ["serve"]

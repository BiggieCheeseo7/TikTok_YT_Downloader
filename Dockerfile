FROM node:24-bookworm-slim AS node

FROM python:3.12-slim-bookworm

ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    HOST=0.0.0.0 \
    PORT=8000

RUN apt-get update \
    && apt-get install -y --no-install-recommends ffmpeg libstdc++6 \
    && rm -rf /var/lib/apt/lists/* \
    && groupadd --gid 10001 clippocket \
    && useradd --uid 10001 --gid 10001 --create-home clippocket

COPY --from=node /usr/local/bin/node /usr/local/bin/node

WORKDIR /app
COPY requirements.txt ./
RUN --mount=type=secret,id=pip_ca \
    if [ -f /run/secrets/pip_ca ]; then export PIP_CERT=/run/secrets/pip_ca; fi \
    && python -m pip install --no-cache-dir -r requirements.txt \
    && python -m pip check \
    && node --version

COPY app.py index.html ./
COPY static ./static
RUN chmod a+r app.py index.html && chmod -R a+rX static

USER 10001:10001
EXPOSE 8000

HEALTHCHECK --interval=30s --timeout=4s --start-period=8s \
    CMD ["python", "-c", "import urllib.request; urllib.request.urlopen('http://127.0.0.1:8000/api/health', timeout=2).close()"]

CMD ["python", "app.py"]

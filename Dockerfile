# syntax=docker/dockerfile:1.7

ARG TRUFFLEHOG_IMAGE=trufflesecurity/trufflehog:latest
FROM ${TRUFFLEHOG_IMAGE} AS trufflehog

FROM python:3.12-slim

ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    PIP_NO_CACHE_DIR=1 \
    PATH="/opt/venv/bin:/usr/local/bin:${PATH}"

RUN apt-get update \
    && apt-get install -y --no-install-recommends ca-certificates git \
    && rm -rf /var/lib/apt/lists/*

COPY --from=trufflehog /usr/bin/trufflehog /usr/local/bin/trufflehog
RUN trufflehog --version && git --version

RUN groupadd --system --gid 10001 githawk \
    && useradd --system --uid 10001 --gid githawk \
       --create-home --home-dir /home/githawk --shell /usr/sbin/nologin githawk

WORKDIR /app

COPY requirements.txt ./
RUN python -m venv /opt/venv \
    && /opt/venv/bin/pip install --upgrade pip \
    && /opt/venv/bin/pip install -r requirements.txt

COPY --chown=githawk:githawk . .
RUN mkdir -p /app/results /app/state \
    && chown -R githawk:githawk /app/results /app/state

USER githawk

CMD ["python", "bot.py"]

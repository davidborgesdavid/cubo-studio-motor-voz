# motor-voz: adaptador leve (sem GPU). Quem usa a GPU é o serviço voicebox do mesmo compose.
FROM python:3.12-slim
ARG APP_UID=1001
ARG APP_GID=1001
# ffmpeg só para converter a fala em MP3 (formato: mp3).
RUN apt-get update && apt-get install -y --no-install-recommends ffmpeg \
 && rm -rf /var/lib/apt/lists/*
RUN (getent group ${APP_GID} || groupadd -g ${APP_GID} studio) \
 && (getent passwd ${APP_UID} || useradd -u ${APP_UID} -g ${APP_GID} -M -d /app -s /usr/sbin/nologin studio)
COPY --from=ghcr.io/astral-sh/uv:0.11.19 /uv /bin/uv
ENV UV_COMPILE_BYTECODE=1 UV_LINK_MODE=copy
WORKDIR /app
COPY pyproject.toml uv.lock README.md ./
RUN uv sync --frozen --no-dev --no-install-project
COPY src ./src
RUN uv sync --frozen --no-dev
ENV STUDIO_ROOT=/studio VOICEBOX_URL=http://voicebox:17493
USER ${APP_UID}:${APP_GID}
EXPOSE 8000
HEALTHCHECK --interval=30s --timeout=5s CMD /app/.venv/bin/python -c "import urllib.request;urllib.request.urlopen('http://127.0.0.1:8000/health')"
CMD ["/app/.venv/bin/uvicorn", "motor.servidor:app", "--host", "0.0.0.0", "--port", "8000"]

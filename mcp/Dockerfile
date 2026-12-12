FROM python:3.12-slim
ARG APP_UID=1001
ARG APP_GID=1001
RUN (getent group ${APP_GID} || groupadd -g ${APP_GID} studio) \
 && (getent passwd ${APP_UID} || useradd -u ${APP_UID} -g ${APP_GID} -M -d /app -s /usr/sbin/nologin studio)
COPY --from=ghcr.io/astral-sh/uv:0.11.19 /uv /bin/uv
ENV UV_COMPILE_BYTECODE=1 UV_LINK_MODE=copy UV_PYTHON_DOWNLOADS=never
WORKDIR /app
COPY pyproject.toml uv.lock ./
RUN uv sync --frozen --no-dev --no-install-project
COPY src ./src
RUN uv sync --frozen --no-dev
USER ${APP_UID}:${APP_GID}
EXPOSE 8000
HEALTHCHECK --interval=30s --timeout=5s --start-period=20s CMD /app/.venv/bin/python -c "import urllib.request;urllib.request.urlopen('http://127.0.0.1:8000/saude')"
CMD ["/app/.venv/bin/uvicorn", "studio_mcp.servidor:app_padrao", "--factory", "--host", "0.0.0.0", "--port", "8000", "--proxy-headers", "--forwarded-allow-ips", "*"]

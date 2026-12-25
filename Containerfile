FROM ghcr.io/astral-sh/uv:0.9-python3.14-trixie-slim AS build
WORKDIR /build
ENV UV_COMPILE_BYTECODE=1 UV_LINK_MODE=copy UV_PROJECT_ENVIRONMENT=/opt/simple-dms
COPY pyproject.toml uv.lock README.md LICENSE ./
RUN uv sync --locked --no-dev --no-install-project --python /usr/local/bin/python3
COPY src ./src
RUN uv sync --locked --no-dev --no-editable --python /usr/local/bin/python3

FROM docker.io/library/python:3.14-slim-trixie
COPY --from=build /opt/simple-dms /opt/simple-dms
ENV PATH=/opt/simple-dms/bin:$PATH PYTHONDONTWRITEBYTECODE=1 PYTHONUNBUFFERED=1
# The time zone database is needed to display times: stop the build if it is missing.
RUN python -c "import zoneinfo; zoneinfo.ZoneInfo('Europe/Paris')" && simple-dms --version
USER 10001:10001
ENTRYPOINT ["simple-dms"]
CMD ["run"]

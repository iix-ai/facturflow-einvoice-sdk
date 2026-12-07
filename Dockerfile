FROM python:3.12-slim

WORKDIR /app

COPY python/ /app/python/

RUN pip install --no-cache-dir /app/python \
    && useradd --create-home --shell /usr/sbin/nologin mcpuser

USER mcpuser

ENV PYTHONUNBUFFERED=1

ENTRYPOINT ["facturflow-mcp"]

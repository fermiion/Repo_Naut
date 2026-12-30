# Minimal non-root image for the zero-dependency RepoNaut CLI.
FROM python:3.13-slim

ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    REPONAUT_HOME=/data/reponaut

WORKDIR /app
COPY pyproject.toml build_backend.py ./
COPY src ./src

RUN pip install --no-cache-dir --no-index --no-build-isolation . \
    && mkdir -p /data/reponaut \
    && chown 65534:65534 /data/reponaut

USER 65534:65534
ENTRYPOINT ["reponaut"]
CMD ["--help"]

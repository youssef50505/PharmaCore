FROM python:3.13-slim

ENV PYTHONDONTWRITEBYTECODE=1 PYTHONUNBUFFERED=1
# pg_dump / pg_restore must be the SAME major version as the database image in docker-compose.yml (postgres:16):
# the Debian default client is a different major and pg_dump refuses to dump a newer server.
# tests/test_deploy_files.py checks that this number matches the compose file.
ARG PG_MAJOR=16
# apt-get upgrade picks up security fixes the base image has not been rebuilt with yet (Trivy: image-scan.yml).
RUN apt-get update && apt-get -y upgrade && apt-get install -y --no-install-recommends curl ca-certificates \
    && install -d /usr/share/postgresql-common/pgdg \
    && curl -fsSL --retry 5 --retry-delay 5 --retry-all-errors https://www.postgresql.org/media/keys/ACCC4CF8.asc -o /usr/share/postgresql-common/pgdg/apt.postgresql.org.asc \
    && . /etc/os-release \
    && echo "deb [signed-by=/usr/share/postgresql-common/pgdg/apt.postgresql.org.asc] https://apt.postgresql.org/pub/repos/apt ${VERSION_CODENAME}-pgdg main" > /etc/apt/sources.list.d/pgdg.list \
    && apt-get update && apt-get install -y --no-install-recommends postgresql-client-${PG_MAJOR} \
    && rm -rf /var/lib/apt/lists/* \
    && pg_dump --version
WORKDIR /srv/backend
COPY requirements.txt .
# pip and setuptools are only needed to install; removing them also removes the copies of msgpack, urllib3 and
# setuptools bundled inside them, which the scanner reports and the app never uses.
RUN pip install --no-cache-dir -r requirements.txt \
    && pip uninstall -y pip setuptools wheel
COPY app ./app
COPY alembic.ini ./alembic.ini
COPY migrations ./migrations
RUN useradd --create-home --uid 10001 pharmacore \
    && mkdir -p /srv/backend/data /srv/backend/backups \
    && chown -R pharmacore /srv/backend
USER pharmacore
EXPOSE 8000
HEALTHCHECK --interval=30s --timeout=5s --start-period=40s --retries=3 \
  CMD curl -fsS http://127.0.0.1:8000/api/health || exit 1
# One worker by default. Raise WEB_CONCURRENCY only with PostgreSQL.
# exec keeps uvicorn as PID 1: docker stop's SIGTERM reaches it directly and triggers the graceful
# shutdown in app.main (background loops finish, pooled connections close). Without exec the shell
# stays PID 1 and the signal never reaches uvicorn.
CMD ["sh", "-c", "exec uvicorn app.main:app --host 0.0.0.0 --port 8000 --workers ${WEB_CONCURRENCY:-1} --proxy-headers --forwarded-allow-ips='*'"]

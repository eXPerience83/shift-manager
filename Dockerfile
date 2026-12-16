FROM python:3.15.3-slim-trixie@sha256:b70a7fb3e60ceaf202ec9643be7d05cfddd334840ec58c54cda64242d743e41d AS base
ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1
# Fixed archive inputs; update the timestamp and libpq pin together after review.
# Expiry checking is disabled only for these intentionally historical signed archives.
RUN printf '%s\n' \
      'deb [signed-by=/usr/share/keyrings/debian-archive-keyring.gpg check-valid-until=no] https://snapshot.debian.org/archive/debian/20261129T220000Z/ trixie main' \
      'deb [signed-by=/usr/share/keyrings/debian-archive-keyring.gpg check-valid-until=no] https://snapshot.debian.org/archive/debian/20261129T220000Z/ trixie-updates main' \
      'deb [signed-by=/usr/share/keyrings/debian-archive-keyring.gpg check-valid-until=no] https://snapshot.debian.org/archive/debian-security/20261216T080000Z/ trixie-security main' \
      > /tmp/shift-snapshot.list \
    && apt-get -o Dir::Etc::sourcelist=/tmp/shift-snapshot.list -o Dir::Etc::sourceparts=- -o APT::Update::Error-Mode=any update \
    && apt-get -o Dir::Etc::sourcelist=/tmp/shift-snapshot.list -o Dir::Etc::sourceparts=- install -y --no-install-recommends libpq5=17.12-0+deb13u1 libzstd1=1.5.7+dfsg-1+deb13u1 \
         libc6=2.41-12+deb13u6 libc-bin=2.41-12+deb13u6 \
         libssl3t64=3.5.10-1~deb13u1 openssl=3.5.10-1~deb13u1 openssl-provider-legacy=3.5.10-1~deb13u1 \
         login.defs=1:4.17.5-0+deb13u1 passwd=1:4.17.5-0+deb13u1 \
    && rm -f /tmp/shift-snapshot.list \
    && rm -rf /var/lib/apt/lists/*
WORKDIR /app

FROM base AS builder
COPY --from=ghcr.io/astral-sh/uv:0.13.15@sha256:9e1afff0fa28872489c48436636abdb8b81f1a7cb4ad2052e73cb28b834f0027 /uv /usr/local/bin/uv
ENV UV_PYTHON_DOWNLOADS=never \
    UV_LINK_MODE=copy
COPY pyproject.toml uv.lock ./
RUN uv lock --check --python /usr/local/bin/python \
    && uv sync --locked --no-dev --no-build --no-install-project --python /usr/local/bin/python \
    && uv cache clean

FROM base AS runtime
ENV PATH="/app/.venv/bin:${PATH}" \
    PYTHONPATH=/app/src \
    DJANGO_SETTINGS_MODULE=shift_manager.settings
RUN /usr/local/bin/python -m pip uninstall --yes setuptools pip \
    && /usr/local/bin/python -c 'import importlib.util, pathlib, shutil, sysconfig; shutil.rmtree(pathlib.Path(sysconfig.get_path("stdlib")) / "ensurepip"); assert importlib.util.find_spec("pip") is None; assert importlib.util.find_spec("setuptools") is None; assert importlib.util.find_spec("ensurepip") is None' \
    && groupadd --gid 10001 app \
    && useradd --uid 10001 --gid 10001 --no-create-home --shell /usr/sbin/nologin app
COPY --from=builder /app/.venv /app/.venv
COPY src/ /app/src/
COPY LICENSE.md NOTICE pyproject.toml /app/
USER 10001:10001
EXPOSE 8000
CMD ["gunicorn", "--config", "python:shift_manager.gunicorn_config", "--workers", "1", "--threads", "2", "--worker-tmp-dir", "/tmp", "--timeout", "20", "shift_manager.wsgi:application"]

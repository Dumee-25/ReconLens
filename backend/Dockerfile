FROM python:3.13-slim

ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    UV_PROJECT_ENVIRONMENT=/opt/venv \
    PATH="/opt/venv/bin:$PATH" \
    RECONLENS_DATA_DIR=/var/lib/reconlens

WORKDIR /srv/backend

RUN pip install --no-cache-dir uv

# Dependencies first, so code changes do not rebuild this layer.
COPY pyproject.toml uv.lock ./
RUN uv sync --frozen --no-dev

COPY app ./app

# Local state (launched experiment runs, model reply cache) lives here; a
# volume mounted on it inherits this ownership.
RUN useradd --create-home reconlens \
    && mkdir -p /var/lib/reconlens \
    && chown reconlens:reconlens /var/lib/reconlens
USER reconlens

EXPOSE 8000
CMD ["uvicorn", "app.main:app", "--host", "0.0.0.0", "--port", "8000"]

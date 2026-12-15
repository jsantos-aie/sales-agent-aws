FROM python:3.12-slim

ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1

WORKDIR /app

# Copia apenas o binário do uv para instalar dependências rápido e com cache
COPY --from=ghcr.io/astral-sh/uv:latest /uv /usr/local/bin/uv

# Instala dependências antes de copiar o código (reaproveita camada em builds futuros)
COPY pyproject.toml ./
RUN uv pip install --system --no-cache -r pyproject.toml

COPY . ./

# Menor privilégio: o container não roda como root
RUN useradd --create-home --shell /bin/bash appuser && chown -R appuser:appuser /app
USER appuser

EXPOSE 8000

# Forma exec (JSON array): uvicorn é o PID 1 e recebe SIGTERM direto no shutdown
CMD ["uvicorn", "app.api:app", "--host", "0.0.0.0", "--port", "8000"]

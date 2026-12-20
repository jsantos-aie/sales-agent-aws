FROM python:3.12-slim

ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    PATH="/app/.venv/bin:$PATH"

WORKDIR /app

# Garante base de fusos horários (ZoneInfo("America/Sao_Paulo")) na imagem slim
RUN apt-get update && apt-get install -y --no-install-recommends tzdata \
    && rm -rf /var/lib/apt/lists/*

# Copia apenas o binário do uv para instalar dependências rápido e com cache
COPY --from=ghcr.io/astral-sh/uv:latest /uv /usr/local/bin/uv

# Instala dependências travadas no uv.lock antes de copiar o código (cache de camadas)
COPY pyproject.toml uv.lock ./
RUN uv sync --frozen --no-dev --no-install-project

COPY . ./

# Menor privilégio: o container não roda como root
RUN useradd --create-home --shell /bin/bash appuser && chown -R appuser:appuser /app
USER appuser

EXPOSE 8000

# Forma exec (JSON array): uvicorn é o PID 1 e recebe SIGTERM direto no shutdown
CMD ["uvicorn", "app.api:app", "--host", "0.0.0.0", "--port", "8000"]

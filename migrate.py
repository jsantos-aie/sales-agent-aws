"""Script avulso de migração para criar as tabelas do checkpointer fora do boot da API."""

import asyncio
import os
import sys
from urllib.parse import quote_plus

import psycopg
from dotenv import load_dotenv
from langgraph.checkpoint.postgres.aio import AsyncPostgresSaver


def montar_url_migracao() -> str:
    """Resolve a URL de migração priorizando DB_MIGRATION_URL ou montando pelas variáveis DB_*."""
    url_direta = os.getenv("DB_MIGRATION_URL", "").strip()
    if url_direta:
        return url_direta

    user = os.getenv("DB_USER", "").strip()
    password = os.getenv("DB_PASSWORD", "").strip()
    host = os.getenv("DB_HOST", "").strip()
    port = os.getenv("DB_PORT", "5432").strip() or "5432"
    name = os.getenv("DB_NAME", "postgres").strip() or "postgres"
    supabase_id = os.getenv("SUPABASE_ID", "").strip()

    faltando = [
        nome
        for nome, valor in (
            ("DB_USER", user),
            ("DB_PASSWORD", password),
            ("DB_HOST", host),
        )
        if not valor
    ]
    if faltando:
        print(
            f"Erro: defina DB_MIGRATION_URL ou preencha {', '.join(faltando)} no ambiente/.env.",
            file=sys.stderr,
        )
        sys.exit(1)

    user_full = f"{user}.{supabase_id}" if supabase_id else user
    senha_escapada = quote_plus(password)
    return f"postgresql://{user_full}:{senha_escapada}@{host}:{port}/{name}"


async def executar_migracao() -> None:
    """Abre conexão avulsa e executa checkpointer.setup() uma única vez."""
    load_dotenv()
    url = montar_url_migracao()

    async with await psycopg.AsyncConnection.connect(
        url, autocommit=True, prepare_threshold=None
    ) as conn:
        checkpointer = AsyncPostgresSaver(conn)
        await checkpointer.setup()

    print("Migração concluída: tabelas do AsyncPostgresSaver prontas no Postgres.")


if __name__ == "__main__":
    asyncio.run(executar_migracao())

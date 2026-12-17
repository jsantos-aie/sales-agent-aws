import re

from psycopg.rows import dict_row
from psycopg_pool import AsyncConnectionPool

from app.config import DATABASE_URL, POOL_MAX_SIZE, POOL_MIN_SIZE

SQL_CLIENTE = """
    SELECT 
        id, nome, cidade, categoria, num_lojas, cadastro_completo,
        pendencias_cadastro, elegivel, motivo_inelegibilidade, optout_em
    FROM 
        public.parceiros
    WHERE 
        telefone = %s
"""


def create_pool() -> AsyncConnectionPool:

    return AsyncConnectionPool(
        conninfo=DATABASE_URL,
        open=False,
        min_size=POOL_MIN_SIZE,
        max_size=POOL_MAX_SIZE,
        kwargs={"autocommit": True, "prepare_threshold": None},
    )


async def buscar_parceiro(pool, telefone: str):

    telefone = re.sub(r"\D", "", telefone)
    if len(telefone) < 10:
        return None

    async with pool.connection() as conn:
        async with conn.cursor(row_factory=dict_row) as cur:
            await cur.execute(SQL_CLIENTE, (telefone,))
            return await cur.fetchone()


def formatar_vetor(vetor: list[float]) -> str:
    return "[" + ",".join(f"{x:.8f}" for x in vetor) + "]"

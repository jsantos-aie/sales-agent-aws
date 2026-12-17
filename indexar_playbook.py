import asyncio

import psycopg
from psycopg.rows import dict_row

from app.config import DATABASE_URL
from app.db import formatar_vetor
from app.llm import get_embedder

SQL_BUSCAR_OBJECOES = """
    SELECT
        id,
        tipo,
        argumento
    FROM
        public.playbook_objecoes
    WHERE
        ativo = true
    ORDER BY
        id
"""

SQL_ATUALIZAR_EMBEDDING = """
    UPDATE 
        public.playbook_objecoes
    SET 
        embedding = %s::vector
    WHERE 
        id = %s
"""


async def indexar_playbook() -> None:
    embedder = get_embedder()

    async with await psycopg.AsyncConnection.connect(
        DATABASE_URL, autocommit=True, prepare_threshold=None
    ) as conn:
        async with conn.cursor(row_factory=dict_row) as cur:
            await cur.execute(SQL_BUSCAR_OBJECOES)
            objecoes = await cur.fetchall()
            for objecao in objecoes:
                tipo_limpo = objecao["tipo"].replace("_", " ")
                texto_para_embed = f"Objeção ({tipo_limpo}): {objecao['argumento']}"
                embedding = await embedder.embed(
                    texto_para_embed, task_type="RETRIEVAL_DOCUMENT"
                )
                await cur.execute(
                    SQL_ATUALIZAR_EMBEDDING,
                    (formatar_vetor(embedding), objecao["id"]),
                )

    print(f"{len(objecoes)} objeções indexadas com sucesso.")


if __name__ == "__main__":
    asyncio.run(indexar_playbook())

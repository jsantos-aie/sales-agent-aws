from zoneinfo import ZoneInfo
import json
import re
from datetime import datetime
import secrets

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

SQL_PRODUTOS = """
    SELECT 
        codigo, nome, descricao, mensalidade, comissao_adicional_pct,
        taxa_adesao, desconto_primeiro_mes_pct, observacao
    FROM 
        public.produtos
    WHERE 
        ativo = true
    ORDER BY
        codigo
"""

SQL_PLAYBOOK_LEXICAL = """
    WITH q AS (
        SELECT replace(
            plainto_tsquery('portuguese', %(consulta)s)::text, '&', '|'
        )::tsquery AS tsq
    )
    SELECT
        p.id, p.tipo, p.argumento
    FROM
        public.playbook_objecoes p, q
    WHERE
        p.ativo = true
        AND q.tsq <> ''::tsquery
        AND p.tsv @@ q.tsq
    ORDER BY
        ts_rank_cd(p.tsv, q.tsq) DESC
    LIMIT
        %(limite)s
"""

SQL_PLAYBOOK_FALLBACK_OUTRO = """
    SELECT
        id, tipo, argumento
    FROM
        public.playbook_objecoes
    WHERE
        ativo = true
        AND tipo = 'outro'
    ORDER BY
        ordem
    LIMIT
        %(limite)s
"""

SQL_PLAYBOOK_HIBRIDO = """ 
    WITH lex AS (
        SELECT
            id,
            row_number() OVER (ORDER BY ts_rank_cd(tsv, plainto_tsquery(
            'portuguese', %(consulta)s)) DESC) AS r_lex
        FROM
            public.playbook_objecoes
        WHERE
            ativo = true 
            AND tsv @@ plainto_tsquery('portuguese', %(consulta)s)
        ORDER BY
            ts_rank_cd(tsv, plainto_tsquery('portuguese', %(consulta)s)) DESC    
        LIMIT
            10
    )
    , sem AS(
        SELECT
            id,
            row_number() OVER (ORDER BY embedding <=> %(vetor)s::vector) AS r_sem
        FROM
            public.playbook_objecoes
        WHERE
            ativo = true
            AND embedding IS NOT NULL
            AND (embedding <=> %(vetor)s::vector) <= %(max_dist)s
        ORDER BY
            (embedding <=> %(vetor)s::vector)
        LIMIT
            10
    )
    SELECT
        p.id,
        p.tipo,
        p.argumento,
        coalesce(1.0 / (60 + lex.r_lex), 0) + coalesce(1.0 / (60 + sem.r_sem), 0) AS rrf
    FROM
        lex
        FULL OUTER JOIN sem
            USING(id)
        INNER JOIN public.playbook_objecoes p
            USING(id)
    ORDER BY rrf DESC
    LIMIT %(limite)s
"""

SQL_PARCEIRO_POR_ID = """
    SELECT 
        id,
        nome,
        cadastro_completo,
        pendencias_cadastro,
        elegivel,
        motivo_inelegibilidade,
        optout_em
    FROM
        public.parceiros
    WHERE
        id = %(id)s
"""

SQL_PRODUTO_POR_CODIGO = """
    SELECT
        codigo,
        nome,
        mensalidade,
        comissao_adicional_pct,
        taxa_adesao,
        desconto_primeiro_mes_pct
    FROM
        public.produtos
    WHERE
        ativo = true
        AND codigo = %(codigo)s
"""

SQL_INSERIR_PROPOSTA = """
    INSERT INTO public.propostas(
        parceiro_id,
        produto_codigo,
        valores,
        link,
        chave_idempotencia
    ) 
    VALUES(
        %(parceiro_id)s,
        %(produto_codigo)s,
        %(valores)s::jsonb,
        %(link)s,
        %(chave_idempotencia)s
    )
    ON CONFLICT (chave_idempotencia) 
    DO NOTHING
    RETURNING 
        id,
        produto_codigo,
        valores,
        link,
        status
"""

SQL_PROPOSTA_POR_CHAVE = """
    SELECT
        id,
        produto_codigo,
        valores,
        link,
        status
    FROM
        public.propostas
    WHERE
        chave_idempotencia = %(chave_idempotencia)s
"""

def data_brasilia(agora: datetime | None = None) -> str:
    if agora is None:
        agora = datetime.now(ZoneInfo("America/Sao_Paulo"))
    return agora.astimezone(ZoneInfo("America/Sao_Paulo")).date().isoformat()



def create_pool() -> AsyncConnectionPool:

    return AsyncConnectionPool(
        conninfo=DATABASE_URL,
        open=False,
        check=AsyncConnectionPool.check_connection,
        min_size=POOL_MIN_SIZE,
        max_size=POOL_MAX_SIZE,
        max_lifetime=300,
        kwargs={"autocommit": True, "prepare_threshold": None},
    )


def formatar_vetor(vetor: list[float]) -> str:
    return "[" + ",".join(f"{x:.8f}" for x in vetor) + "]"


async def buscar_parceiro(pool, telefone: str) -> dict | None:

    telefone = re.sub(r"\D", "", telefone)
    if len(telefone) < 10:
        return None

    async with pool.connection() as conn:
        async with conn.cursor(row_factory=dict_row) as cur:
            await cur.execute(SQL_CLIENTE, (telefone,))
            return await cur.fetchone()


async def listar_produtos(pool) -> list[dict]:

    async with pool.connection() as conn:
        async with conn.cursor(row_factory=dict_row) as cur:
            await cur.execute(SQL_PRODUTOS)
            return await cur.fetchall()


async def buscar_playbook_hibrido(
    pool,
    consulta: str,
    vetor: list[float] | None,
    limite: int = 3,
    max_dist: float = 0.40,
) -> list[dict]:
    async with pool.connection() as conn:
        async with conn.cursor(row_factory=dict_row) as cur:
            if vetor is None:
                await cur.execute(
                    SQL_PLAYBOOK_LEXICAL, {"consulta": consulta, "limite": limite}
                )
            else:
                await cur.execute(
                    SQL_PLAYBOOK_HIBRIDO,
                    {
                        "consulta": consulta,
                        "vetor": formatar_vetor(vetor),
                        "limite": limite,
                        "max_dist": max_dist,
                    },
                )
            resultados = await cur.fetchall()
            if not resultados:
                await cur.execute(SQL_PLAYBOOK_FALLBACK_OUTRO, {"limite": limite})
                resultados = await cur.fetchall()
            return resultados


def validar_parceiro_para_proposta(parceiro: dict | None) -> str | None:
    if not parceiro:
        return "Não foi possível encontrar o parceiro"
    if parceiro["optout_em"] is not None:
        return "O parceiro optou por não receber propostas"
    if parceiro["cadastro_completo"] is not True:
        pendencias = (
            ", ".join(parceiro["pendencias_cadastro"] or []) or "não especificadas"
        )
        return f"Cadastro incompleto, com as seguintes pendências: {pendencias}"
    if parceiro["elegivel"] is not True:
        return parceiro["motivo_inelegibilidade"] or "Parceiro não elegível"
    return None


def montar_valores_produto(produto: dict) -> dict:
    campos = (
        "mensalidade",
        "comissao_adicional_pct",
        "taxa_adesao",
        "desconto_primeiro_mes_pct",
    )
    return {
        campo: float(produto[campo]) if produto[campo] is not None else None
        for campo in campos
    }


async def criar_proposta(pool, parceiro_id: str, produto_codigo: str, agora: datetime | None = None) -> dict:
    async with pool.connection() as conn:
        async with conn.cursor(row_factory=dict_row) as cur:
            await cur.execute(SQL_PARCEIRO_POR_ID, {"id": parceiro_id})
            parceiro = await cur.fetchone()
            if erro := validar_parceiro_para_proposta(parceiro):
                return {"ok": False, "motivo": erro}

            await cur.execute(SQL_PRODUTO_POR_CODIGO, {"codigo": produto_codigo})
            produto = await cur.fetchone()
            if not produto:
                return {"ok": False, "motivo": "Não foi possível encontrar o produto"}

            chave = f"{parceiro_id}:{produto_codigo}:{data_brasilia(agora)}"
            valores = montar_valores_produto(produto)
            link = f"https://portal.foodco.example/propostas/{secrets.token_urlsafe(16)}"

            await cur.execute(
                SQL_INSERIR_PROPOSTA,
                {
                    "parceiro_id": parceiro_id,
                    "produto_codigo": produto_codigo,
                    "valores": json.dumps(valores),
                    "link": link,
                    "chave_idempotencia": chave,
                },
            )
            nova = await cur.fetchone()
            if nova:
                return {"ok": True, "duplicada": False, "proposta": nova}

            await cur.execute(SQL_PROPOSTA_POR_CHAVE, {"chave_idempotencia": chave})
            existente = await cur.fetchone()
            return {"ok": True, "duplicada": True, "proposta": existente}

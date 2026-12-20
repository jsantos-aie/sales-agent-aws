import json
import asyncio
from langchain_core.runnables import RunnableConfig
from langchain_core.tools import tool
from app.db import buscar_playbook_hibrido, criar_proposta, listar_produtos
from psycopg_pool import AsyncConnectionPool
from app.llm import Embedder

EMBED_TIMEOUT_S = 3


def _serializar(dados) -> str:
    return json.dumps(dados, ensure_ascii=False, default=str)


def criar_tools(pool: AsyncConnectionPool, embedder: Embedder):
    @tool
    async def consultar_catalogo():
        """
        Lista os produtos ativos com mensalidades,
        comissões e taxas exatas da tabela comercial.
        """
        produtos = await listar_produtos(pool)
        return _serializar(produtos)

    @tool
    async def playbook_objecoes(consulta: str):
        """
        Busca argumentos comerciais no playbook de objeções para responder dúvidas ou
        resistências do restaurante (preço, concorrente, tempo, desconto)
        """
        try:
            async with asyncio.timeout(EMBED_TIMEOUT_S):
                vetor = await embedder.embed(consulta, task_type="RETRIEVAL_QUERY")
        except Exception:
            vetor = None

        playbooks = await buscar_playbook_hibrido(pool, consulta, vetor)
        return _serializar(playbooks)

    @tool
    async def registrar_proposta(produto_codigo: str, config: RunnableConfig):
        """
        Registra uma proposta comercial para o restaurante autenticado.
        Chame somente quando o parceiro confirmar interesse em contratar um produto.
        Use o código exato do catálogo (ex.: cupom_turbo, destaque_busca, entrega_parceira).
        """
        parceiro_id = config["configurable"].get("parceiro_id")
        if not parceiro_id:
            raise ValueError("Parceiro não identificado")

        proposta = await criar_proposta(pool, parceiro_id, produto_codigo)
        return _serializar(proposta)

    return [consultar_catalogo, playbook_objecoes, registrar_proposta]

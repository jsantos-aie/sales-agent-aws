import httpx2
import asyncio
import hashlib
import hmac
import json
import logging
import time
from contextlib import asynccontextmanager

from fastapi import Depends, FastAPI, Header, HTTPException, Request
from langchain_core.exceptions import ModelRateLimitError, ModelTimeoutError, ModelAPIError
from langchain_core.messages import AIMessage
from psycopg import OperationalError
from psycopg_pool import AsyncConnectionPool, PoolTimeout
from pydantic import BaseModel
from pydantic import Field
from langgraph.errors import GraphRecursionError

from app.agent import PROMPT_VERSION, criar_grafo, montar_contexto
from app.config import CHAT_TOKEN, WHATSAPP_APP_SECRET
from app.db import buscar_parceiro, create_pool
from app.fila import criar_fila

logger = logging.getLogger("sales_agent")
if not logger.handlers:
    _handler = logging.StreamHandler()
    _handler.setFormatter(logging.Formatter("%(message)s"))
    logger.addHandler(_handler)
logger.setLevel(logging.INFO)

TURN_TIMEOUT_S = 25


@asynccontextmanager
async def lifespan(app: FastAPI):
    pool = create_pool()
    await pool.open()
    app.state.pool = pool
    app.state.grafo = criar_grafo(app.state.pool)
    app.state.fila = criar_fila()
    try:
        yield
    finally:
        await pool.close()


app = FastAPI(lifespan=lifespan)


def assinatura_valida(corpo: bytes, assinatura: str, segredo: str) -> bool:
    if not segredo:
        return False

    esperado = "sha256=" + hmac.new(segredo.encode(), corpo, hashlib.sha256).hexdigest()

    return hmac.compare_digest(esperado, assinatura or "")


@app.post("/webhook/whatsapp")
async def receber(request: Request):
    corpo = await request.body()

    if not assinatura_valida(
        corpo, request.headers.get("X-Hub-Signature-256", ""), WHATSAPP_APP_SECRET
    ):
        raise HTTPException(401, "assinatura inválida")

    fila = request.app.state.fila
    if fila is None:
        raise HTTPException(503, "fila não configurada")

    evento = await request.json()

    for entrada in evento["entry"]:
        for mudanca in entrada["changes"]:
            for mensagem in mudanca["value"].get("messages", []):
                if mensagem["type"] == "system":
                    continue
                await fila.enviar(
                    conversa=mensagem.get("from_user_id") or mensagem["from"],
                    id_mensagem=mensagem["id"],
                    mensagem=mensagem,
                )

    return {"status": "na fila"}


@app.get("/healthz")
async def healthz():
    return {"ok": True}

@app.get("/readyz")
async def readyz(request: Request):
    try:
        async with asyncio.timeout(2):
            async with request.app.state.pool.connection() as conn:
                await conn.execute("SELECT 1")
                return {"ok": True}
    except (OperationalError, PoolTimeout, asyncio.TimeoutError):
        raise HTTPException(503, "Database Unavailable")


async def verificar_token(authorization: str = Header("")):
    if not CHAT_TOKEN or not hmac.compare_digest(
        authorization.encode(), f"Bearer {CHAT_TOKEN}".encode()
    ):
        raise HTTPException(401, "token inválido")


class ChatRequest(BaseModel):
    telefone: str
    texto: str = Field(min_length=1, max_length=2000)


def _extrair_metricas_turno(
    mensagens: list, is_optout: bool
) -> tuple[int, int, int, list[str]]:
    if is_optout:
        return 0, 0, 0, []

    idx_human = -1
    for i, m in enumerate(mensagens):
        if getattr(m, "type", None) == "human":
            idx_human = i

    novas = mensagens[idx_human + 1 :] if idx_human >= 0 else mensagens
    chamadas_llm = 0
    tokens_entrada = 0
    tokens_saida = 0
    tools_usadas: list[str] = []

    for m in novas:
        if not isinstance(m, AIMessage):
            continue
        chamadas_llm += 1
        usage = getattr(m, "usage_metadata", None) or {}
        tokens_entrada += int(usage.get("input_tokens") or 0)
        tokens_saida += int(usage.get("output_tokens") or 0)
        for tc in getattr(m, "tool_calls", None) or []:
            if tc.get("name"):
                tools_usadas.append(tc["name"])

    return chamadas_llm, tokens_entrada, tokens_saida, tools_usadas


async def atender(pool: AsyncConnectionPool, grafo, telefone: str, texto: str) -> str:
    t0 = time.perf_counter()
    thread_id = None
    chamadas_llm = 0
    tokens_entrada = 0
    tokens_saida = 0
    tools_usadas: list[str] = []
    resultado_turno = "erro"

    try:
        parceiro = await buscar_parceiro(pool, telefone)
        if not parceiro:
            resultado_turno = "parceiro_nao_encontrado"
            return "Parceiro não encontrado"

        thread_id = f"parceiro-{parceiro['id']}"
        is_optout = parceiro["optout_em"] is not None

        config = {
            "configurable": {
                "thread_id": thread_id,
                "contexto_message": montar_contexto(parceiro),
                "parceiro_id": str(parceiro["id"]),
                "optout_em": parceiro["optout_em"],
            },
            "recursion_limit": 8,
        }

        async with asyncio.timeout(TURN_TIMEOUT_S):
            resultado = await grafo.ainvoke(
                {"messages": [("user", texto)]}, config=config
            )

        chamadas_llm, tokens_entrada, tokens_saida, tools_usadas = (
            _extrair_metricas_turno(resultado["messages"], is_optout)
        )
        resultado_turno = "optout" if is_optout else "ok"

        return (
            resultado["messages"][-1].text or ""
        ).strip() or "Desculpe, não consegui responder agora"

    except GraphRecursionError:
        resultado_turno = "recursion_limit"
        return "Não consegui concluir sua consulta agora. Pode reformular sua solicitação?"

    except (asyncio.TimeoutError, ModelTimeoutError, httpx2.TimeoutException):
        resultado_turno = "timeout_504"
        raise HTTPException(504, "Gateway Timeout")

    except (OperationalError, PoolTimeout, ModelAPIError):
        resultado_turno = "indisponivel_503"
        raise HTTPException(503, "Service Unavailable")

    except ModelRateLimitError:
        resultado_turno = "rate_limit_429"
        raise HTTPException(429, "LLM Provider Exhausted", headers={"Retry-After": "3"})

    finally:
        duracao_ms = round((time.perf_counter() - t0) * 1000)
        logger.info(
            json.dumps(
                {
                    "evento": "turno",
                    "thread_id": thread_id,
                    "versao_prompt": PROMPT_VERSION,
                    "duracao_ms": duracao_ms,
                    "chamadas_llm": chamadas_llm,
                    "tokens_entrada": tokens_entrada,
                    "tokens_saida": tokens_saida,
                    "tools_usadas": tools_usadas,
                    "resultado": resultado_turno,
                },
                ensure_ascii=False,
            )
        )


@app.post("/chat")
async def chat(request: Request, body: ChatRequest, _: None = Depends(verificar_token)):
    resposta = await atender(
        request.app.state.pool, request.app.state.grafo, body.telefone, body.texto
    )

    return {"resposta": resposta}

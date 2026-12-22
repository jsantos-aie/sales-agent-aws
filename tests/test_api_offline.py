import asyncio
import hashlib
import hmac
import json
import logging
import time
from contextlib import asynccontextmanager

from langchain_core.messages import AIMessage
from psycopg import OperationalError

import app.api as api
import app.tools as tools_mod
from migrate import montar_url_migracao
from app.llm import FakeEmbedder
from app.tools import criar_tools
from tests.conftest import (
    PARCEIRO_OPTOUT,
    FilaFalsa,
    cliente_gemini_real,
    evento_meta,
    mensagem_texto,
)

HEADERS_VALIDOS = {"Authorization": "Bearer tok-teste"}


def test_chat_sem_token_retorna_401(criar_cliente):
    client = criar_cliente()
    resp = client.post(
        "/chat",
        json={"telefone": "5511900000001", "texto": "oi"},
    )
    assert resp.status_code == 401


def test_chat_texto_muito_grande_retorna_422(criar_cliente):
    client = criar_cliente()
    resp = client.post(
        "/chat",
        json={"telefone": "5511900000001", "texto": "a" * 3000},
        headers=HEADERS_VALIDOS,
    )
    assert resp.status_code == 422


def test_gemini_cota_retorna_429(criar_cliente, servidor_gemini_falso, monkeypatch):
    servidor_gemini_falso.set_mode("429")
    llm = cliente_gemini_real(servidor_gemini_falso, monkeypatch)
    client = criar_cliente(llm=llm)
    resp = client.post(
        "/chat",
        json={"telefone": "5511900000001", "texto": "oi"},
        headers=HEADERS_VALIDOS,
    )
    assert resp.status_code == 429
    assert resp.headers.get("retry-after") == "3"


def test_gemini_erro_503_retorna_503(criar_cliente, servidor_gemini_falso, monkeypatch):
    servidor_gemini_falso.set_mode("503")
    llm = cliente_gemini_real(servidor_gemini_falso, monkeypatch)
    client = criar_cliente(llm=llm)
    resp = client.post(
        "/chat",
        json={"telefone": "5511900000001", "texto": "oi"},
        headers=HEADERS_VALIDOS,
    )
    assert resp.status_code == 503


def test_gemini_timeout_retorna_504(criar_cliente, servidor_gemini_falso, monkeypatch):
    servidor_gemini_falso.set_mode("timeout")
    llm = cliente_gemini_real(servidor_gemini_falso, monkeypatch)
    client = criar_cliente(llm=llm)
    resp = client.post(
        "/chat",
        json={"telefone": "5511900000001", "texto": "oi"},
        headers=HEADERS_VALIDOS,
    )
    assert resp.status_code == 504


def test_optout_nao_chama_modelo(criar_cliente):
    class SpyLLM:
        def __init__(self):
            self.chamadas = 0

        async def ainvoke(self, mensagens):
            self.chamadas += 1
            return AIMessage(content="não deveria chamar")

        def bind_tools(self, tools):
            return self

    spy = SpyLLM()
    client = criar_cliente(llm=spy, parceiro=PARCEIRO_OPTOUT)
    resp = client.post(
        "/chat",
        json={"telefone": "5511900000003", "texto": "oi"},
        headers=HEADERS_VALIDOS,
    )
    assert resp.status_code == 200
    assert spy.chamadas == 0


def test_tool_registrar_proposta_nao_expoe_parceiro_id():
    tools = criar_tools(pool=None, embedder=FakeEmbedder())
    tool = next(t for t in tools if t.name == "registrar_proposta")
    campos = list(tool.args_schema.model_json_schema()["properties"].keys())
    assert "parceiro_id" not in campos
    assert "produto_codigo" in campos


def test_loop_tools_retorna_resposta_util(criar_cliente, monkeypatch):
    class LoopLLM:
        def __init__(self):
            self.chamadas = 0

        async def ainvoke(self, mensagens):
            self.chamadas += 1
            return AIMessage(
                content="",
                tool_calls=[
                    {
                        "name": "consultar_catalogo",
                        "args": {},
                        "id": f"call_{self.chamadas}",
                    }
                ],
            )

        def bind_tools(self, tools):
            return self

    async def fake_listar_produtos(pool):
        return [{"codigo": "destaque_busca", "nome": "Destaque", "mensalidade": 149.9}]

    monkeypatch.setattr(tools_mod, "listar_produtos", fake_listar_produtos)
    client = criar_cliente(llm=LoopLLM())
    resp = client.post(
        "/chat",
        json={"telefone": "5511900000001", "texto": "oi"},
        headers=HEADERS_VALIDOS,
    )
    assert resp.status_code == 200
    assert "resposta" in resp.json()


def test_readyz_retorna_503_e_healthz_200_com_banco_fora(criar_cliente):
    class PoolFora:
        @asynccontextmanager
        async def connection(self):
            raise OperationalError("banco fora")
            yield  # pragma: no cover

    client = criar_cliente()
    api.app.state.pool = PoolFora()

    assert client.get("/healthz").status_code == 200
    assert client.get("/readyz").status_code == 503


def test_log_json_por_turno_sem_pii(criar_cliente, caplog):
    client = criar_cliente()
    with caplog.at_level(logging.INFO, logger="sales_agent"):
        resp = client.post(
            "/chat",
            json={"telefone": "5511988887777", "texto": "segredo do cliente 123"},
            headers=HEADERS_VALIDOS,
        )

    assert resp.status_code == 200
    assert len(caplog.records) >= 1

    raw = caplog.records[-1].message
    dados = json.loads(raw)

    assert {
        "evento",
        "thread_id",
        "versao_prompt",
        "duracao_ms",
        "chamadas_llm",
        "tokens_entrada",
        "tokens_saida",
        "tools_usadas",
        "resultado",
    } <= set(dados.keys())
    assert dados["evento"] == "turno"
    assert dados["versao_prompt"] == "v1"
    assert dados["chamadas_llm"] == 1
    assert dados["resultado"] == "ok"
    assert dados["duracao_ms"] >= 0
    assert dados["tools_usadas"] == []
    assert "5511988887777" not in raw
    assert "segredo do cliente 123" not in raw
    assert api.logger.getEffectiveLevel() == logging.INFO
    assert len(api.logger.handlers) >= 1


def test_webhook_hmac_fail_closed_e_assinatura_valida(criar_cliente, monkeypatch):
    client = criar_cliente()
    api.app.state.fila = FilaFalsa()
    corpo = json.dumps(evento_meta(mensagem_texto("wamid-1", "oi"))).encode()

    monkeypatch.setattr(api, "WHATSAPP_APP_SECRET", "")
    resp_sem_segredo = client.post(
        "/webhook/whatsapp",
        content=corpo,
        headers={"Content-Type": "application/json", "X-Hub-Signature-256": "sha256=abc"},
    )
    assert resp_sem_segredo.status_code == 401

    monkeypatch.setattr(api, "WHATSAPP_APP_SECRET", "segredo")
    resp_invalida = client.post(
        "/webhook/whatsapp",
        content=corpo,
        headers={"Content-Type": "application/json", "X-Hub-Signature-256": "sha256=errada"},
    )
    assert resp_invalida.status_code == 401

    assinatura = "sha256=" + hmac.new(b"segredo", corpo, hashlib.sha256).hexdigest()
    resp_valida = client.post(
        "/webhook/whatsapp",
        content=corpo,
        headers={"Content-Type": "application/json", "X-Hub-Signature-256": assinatura},
    )
    assert resp_valida.status_code == 200
    assert resp_valida.json() == {"status": "na fila"}
    assert len(api.app.state.fila.enviadas) == 1


def test_resposta_vazia_retorna_fallback(criar_cliente):
    class EmptyLLM:
        async def ainvoke(self, mensagens):
            return AIMessage(content="   ")

        def bind_tools(self, tools):
            return self

    client = criar_cliente(llm=EmptyLLM())
    resp = client.post(
        "/chat",
        json={"telefone": "5511900000001", "texto": "oi"},
        headers=HEADERS_VALIDOS,
    )
    assert resp.status_code == 200
    assert resp.json()["resposta"] == "Desculpe, não consegui responder agora"


def test_timeout_total_do_turno_retorna_504(criar_cliente, monkeypatch):
    class SlowLLM:
        async def ainvoke(self, mensagens):
            await asyncio.sleep(1.0)
            return AIMessage(content="tarde demais")

        def bind_tools(self, tools):
            return self

    monkeypatch.setattr(api, "TURN_TIMEOUT_S", 0.15)
    client = criar_cliente(llm=SlowLLM())
    t0 = time.perf_counter()
    resp = client.post(
        "/chat",
        json={"telefone": "5511900000001", "texto": "oi"},
        headers=HEADERS_VALIDOS,
    )
    dt = time.perf_counter() - t0
    assert resp.status_code == 504
    assert dt < 0.8


def test_embedding_lento_cai_no_fallback_lexical(monkeypatch):
    class SlowEmbedder:
        async def embed(self, texto, task_type="RETRIEVAL_QUERY"):
            await asyncio.sleep(0.5)
            return [0.1] * 768

    vetores_recebidos = []

    async def fake_buscar_playbook(pool, consulta, vetor, limite=3):
        vetores_recebidos.append(vetor)
        return [{"id": 1, "tipo": "preco", "argumento": "ok"}]

    monkeypatch.setattr(tools_mod, "EMBED_TIMEOUT_S", 0.1)
    monkeypatch.setattr(tools_mod, "buscar_playbook_hibrido", fake_buscar_playbook)
    tools = criar_tools(pool=None, embedder=SlowEmbedder())
    tool = next(t for t in tools if t.name == "playbook_objecoes")

    t0 = time.perf_counter()
    asyncio.run(tool.ainvoke({"consulta": "caro"}))
    dt = time.perf_counter() - t0

    assert vetores_recebidos == [None]
    assert dt < 0.4


def test_migrate_url_respeita_supabase_id(monkeypatch):
    monkeypatch.setenv("DB_MIGRATION_URL", "")
    monkeypatch.setenv("DB_USER", "postgres")
    monkeypatch.setenv("DB_PASSWORD", "123")
    monkeypatch.setenv("DB_HOST", "db.local")
    monkeypatch.setenv("SUPABASE_ID", "projxyz")
    assert montar_url_migracao().startswith("postgresql://postgres.projxyz:123@db.local:")

    monkeypatch.setenv("SUPABASE_ID", "")
    assert montar_url_migracao().startswith("postgresql://postgres:123@db.local:")
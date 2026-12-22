import json
import threading
import time
from dataclasses import dataclass
from datetime import datetime, timezone
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

import pytest
from fastapi.testclient import TestClient
from langchain_google_genai import ChatGoogleGenerativeAI
from langgraph.checkpoint.memory import MemorySaver

import app.api as api
from app.agent import criar_grafo
from app.llm import FakeEmbedder, FakeLLM

PARCEIRO_ATIVO = {
    "id": "11111111-1111-1111-1111-111111111111",
    "nome": "Cantina da Nonna",
    "cidade": "São Paulo",
    "categoria": "Italiana",
    "num_lojas": 1,
    "cadastro_completo": True,
    "pendencias_cadastro": [],
    "elegivel": True,
    "motivo_inelegibilidade": None,
    "optout_em": None,
}

PARCEIRO_OPTOUT = {
    **PARCEIRO_ATIVO,
    "id": "22222222-2222-2222-2222-222222222222",
    "optout_em": datetime(2026, 12, 1, 12, 0, tzinfo=timezone.utc),
}


@dataclass
class FakeGeminiServer:
    url: str
    _modo: dict

    def set_mode(self, modo: str) -> None:
        self._modo["atual"] = modo


@pytest.fixture
def servidor_gemini_falso():
    modo = {"atual": "503"}

    class Handler(BaseHTTPRequestHandler):
        def log_message(self, *args):
            pass

        def do_POST(self):
            tamanho = int(self.headers.get("Content-Length", 0))
            _ = self.rfile.read(tamanho)
            atual = modo["atual"]

            if atual == "timeout":
                time.sleep(2.0)
                return

            respostas = {
                "503": (
                    503,
                    {
                        "error": {
                            "code": 503,
                            "message": "Service Unavailable",
                            "status": "UNAVAILABLE",
                        }
                    },
                ),
                "429": (
                    429,
                    {
                        "error": {
                            "code": 429,
                            "message": "Quota exceeded",
                            "status": "RESOURCE_EXHAUSTED",
                        }
                    },
                ),
                "400": (
                    400,
                    {
                        "error": {
                            "code": 400,
                            "message": "Invalid argument",
                            "status": "INVALID_ARGUMENT",
                        }
                    },
                ),
            }
            status, payload = respostas[atual]
            raw = json.dumps(payload).encode()
            self.send_response(status)
            self.send_header("Content-Type", "application/json")
            self.send_header("Content-Length", str(len(raw)))
            self.end_headers()
            self.wfile.write(raw)

    server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
    port = server.server_address[1]
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    try:
        yield FakeGeminiServer(url=f"http://127.0.0.1:{port}", _modo=modo)
    finally:
        server.shutdown()
        server.server_close()


def cliente_gemini_real(servidor_gemini_falso: FakeGeminiServer, monkeypatch):
    monkeypatch.setenv("GOOGLE_GEMINI_BASE_URL", servidor_gemini_falso.url)
    return ChatGoogleGenerativeAI(
        model="gemini-2.5-flash",
        google_api_key="fake-key",
        timeout=1,
        max_retries=1,
    )


@pytest.fixture
def criar_cliente(monkeypatch):
    def montar(llm=None, parceiro=PARCEIRO_ATIVO, token="tok-teste"):
        monkeypatch.setattr(api, "CHAT_TOKEN", token)

        async def fake_buscar_parceiro(pool, telefone):
            return parceiro

        monkeypatch.setattr(api, "buscar_parceiro", fake_buscar_parceiro)
        grafo = criar_grafo(
            pool=None,
            llm=llm or FakeLLM(),
            embedder=FakeEmbedder(),
            checkpointer=MemorySaver(),
        )
        api.app.state.pool = None
        api.app.state.grafo = grafo
        return TestClient(api.app, raise_server_exceptions=False)

    return montar


class FilaFalsa:
    def __init__(self):
        self.enviadas = []
        self.apagadas = []
        self.devolvidas = []

    async def enviar(self, conversa, id_mensagem, mensagem):
        self.enviadas.append((conversa, id_mensagem))

    async def apagar(self, item):
        self.apagadas.append(item["MessageId"])

    async def devolver(self, item, segundos):
        self.devolvidas.append((item["MessageId"], segundos))


def mensagem_texto(id_mensagem, texto, **campos):
    return {
        "from": "5511900000001",
        "id": id_mensagem,
        "type": "text",
        "text": {"body": texto},
        **campos,
    }


def evento_meta(*mensagens):
    return {"entry": [{"changes": [{"value": {"messages": list(mensagens)}}]}]}

import asyncio
import hashlib
import hmac
import json

import pytest

import app.api as api
import app.worker as worker
from tests.conftest import FilaFalsa, evento_meta, mensagem_texto


@pytest.fixture
def chamar_webhook(criar_cliente, monkeypatch):
    monkeypatch.setattr(api, "WHATSAPP_APP_SECRET", "segredo")
    client = criar_cliente()

    def chamar(evento, fila):
        api.app.state.fila = fila
        corpo = json.dumps(evento).encode()
        assinatura = hmac.new(b"segredo", corpo, hashlib.sha256).hexdigest()
        return client.post(
            "/webhook/whatsapp",
            content=corpo,
            headers={"X-Hub-Signature-256": "sha256=" + assinatura},
        )

    return chamar


def test_webhook_envia_todas_as_mensagens_do_evento(chamar_webhook):
    fila = FilaFalsa()
    evento = evento_meta(mensagem_texto("w1", "oi"), mensagem_texto("w2", "tá caro"))
    assert chamar_webhook(evento, fila).status_code == 200
    assert [id_mensagem for _, id_mensagem in fila.enviadas] == ["w1", "w2"]


def test_webhook_ignora_status_e_troca_de_numero(chamar_webhook):
    fila = FilaFalsa()
    status = {"entry": [{"changes": [{"value": {"statuses": [{"id": "w1"}]}}]}]}
    sistema = evento_meta({"from": "55", "id": "w2", "type": "system", "system": {}})
    assert chamar_webhook(status, fila).status_code == 200
    assert chamar_webhook(sistema, fila).status_code == 200
    assert fila.enviadas == []


def test_webhook_identifica_pelo_id_da_meta_e_aceita_sem_telefone(chamar_webhook):
    fila = FilaFalsa()
    sem_telefone = mensagem_texto("w2", "e frete?", from_user_id="BR.77")
    del sem_telefone["from"]
    evento = evento_meta(
        mensagem_texto("w1", "oi", from_user_id="BR.77"),
        sem_telefone,
        mensagem_texto("w3", "bom dia"),
    )
    assert chamar_webhook(evento, fila).status_code == 200
    assert fila.enviadas == [("BR.77", "w1"), ("BR.77", "w2"), ("5511900000001", "w3")]


def test_webhook_sem_fila_devolve_503_para_a_meta_reenviar(chamar_webhook):
    evento = evento_meta(mensagem_texto("w1", "oi"))
    assert chamar_webhook(evento, None).status_code == 503


def item(id_mensagem, pessoa, mensagem, vezes):
    return {
        "MessageId": id_mensagem,
        "Body": json.dumps(mensagem),
        "Attributes": {
            "MessageGroupId": pessoa,
            "ApproximateReceiveCount": str(vezes),
        },
    }


@pytest.fixture
def atendidos(monkeypatch):
    chamadas = []

    async def atender_falso(pool, grafo, telefone, texto):
        if "quebra" in texto:
            raise RuntimeError("modelo fora do ar")
        chamadas.append((telefone, texto))
        return "ok"

    monkeypatch.setattr(worker, "atender", atender_falso)
    return chamadas


def rodar(fila, *itens):
    asyncio.run(worker.processar(fila, None, None, list(itens)))


def test_worker_primeira_vez_so_devolve(atendidos):
    fila = FilaFalsa()
    rodar(fila, item("a", "maria", mensagem_texto("w1", "oi"), vezes=1))
    assert fila.devolvidas == [("a", worker.ESPERA_S)]
    assert atendidos == [] and fila.apagadas == []


def test_worker_junta_por_pessoa_sem_misturar(atendidos):
    fila = FilaFalsa()
    rodar(
        fila,
        item("a", "maria", mensagem_texto("w1", "oi"), vezes=2),
        item("b", "joao", mensagem_texto("w2", "bom dia", **{"from": "5511900000002"}), vezes=2),
        item("c", "maria", mensagem_texto("w3", "tá caro"), vezes=1),
    )
    assert sorted(atendidos) == [
        ("5511900000001", "oi\ntá caro"),
        ("5511900000002", "bom dia"),
    ]
    assert sorted(fila.apagadas) == ["a", "b", "c"]


def test_worker_erro_de_uma_pessoa_nao_afeta_a_outra(atendidos):
    fila = FilaFalsa()
    rodar(
        fila,
        item("a", "maria", mensagem_texto("w1", "quebra"), vezes=2),
        item("b", "joao", mensagem_texto("w2", "bom dia"), vezes=2),
    )
    assert fila.apagadas == ["b"]
    assert atendidos == [("5511900000001", "bom dia")]


def test_worker_so_audio_pede_texto_sem_chamar_o_modelo(atendidos, capsys):
    fila = FilaFalsa()
    audio = {"from": "5511900000001", "id": "w1", "type": "audio", "audio": {"id": "9"}}
    rodar(fila, item("a", "maria", audio, vezes=2))
    assert worker.PEDIR_TEXTO in capsys.readouterr().out
    assert atendidos == [] and fila.apagadas == ["a"]


def test_worker_atende_pessoas_ao_mesmo_tempo(monkeypatch):
    juntos = {"agora": 0, "maximo": 0}

    async def atender_lento(pool, grafo, telefone, texto):
        juntos["agora"] += 1
        juntos["maximo"] = max(juntos["maximo"], juntos["agora"])
        await asyncio.sleep(0.05)
        juntos["agora"] -= 1
        return "ok"

    monkeypatch.setattr(worker, "atender", atender_lento)
    itens = [item(p, p, mensagem_texto(p, "oi"), vezes=2) for p in ("a", "b", "c")]
    rodar(FilaFalsa(), *itens)
    assert juntos["maximo"] == 3

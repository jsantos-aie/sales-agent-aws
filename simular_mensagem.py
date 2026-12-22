"""Imita a Meta: assina e envia mensagens de texto ao webhook local.

Uso: uv run python simular_mensagem.py "oi" "tá caro" "tem desconto?"
"""

import hashlib
import hmac
import json
import sys
import time
import urllib.request

from app.config import WHATSAPP_APP_SECRET

URL = "http://localhost:8000/webhook/whatsapp"
TELEFONE = "5511900000001"  # parceiro fictício do sql/002_seed_exemplo.sql


def enviar(texto: str):
    mensagem = {
        "from": TELEFONE,
        "id": f"wamid-{time.time_ns()}",
        "type": "text",
        "text": {"body": texto},
    }
    evento = {"entry": [{"changes": [{"value": {"messages": [mensagem]}}]}]}
    corpo = json.dumps(evento).encode()
    assinatura = hmac.new(WHATSAPP_APP_SECRET.encode(), corpo, hashlib.sha256)
    pedido = urllib.request.Request(
        URL,
        data=corpo,
        headers={
            "Content-Type": "application/json",
            "X-Hub-Signature-256": "sha256=" + assinatura.hexdigest(),
        },
    )
    with urllib.request.urlopen(pedido) as resposta:
        print(texto, "→", resposta.read().decode())


if __name__ == "__main__":
    for texto in sys.argv[1:] or ["oi"]:
        enviar(texto)
        time.sleep(1)

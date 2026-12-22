import asyncio
import json

from app.agent import criar_grafo
from app.api import atender
from app.db import create_pool
from app.fila import criar_fila

ESPERA_S = 5
PEDIR_TEXTO = (
    "No momento ainda não consigo ouvir áudios ou ver imagens, "
    "pode digitar sua mensagem?"
)


def separar_por_pessoa(itens: list[dict]) -> dict[str, list[dict]]:
    pessoas = {}
    for item in itens:
        pessoa = item["Attributes"]["MessageGroupId"]
        if pessoa not in pessoas:
            pessoas[pessoa] = []
        pessoas[pessoa].append(item)
    return pessoas


async def responder(pool, grafo, mensagens: list[dict]) -> str:
    textos = [m["text"]["body"] for m in mensagens if m["type"] == "text"]
    if not textos:
        return PEDIR_TEXTO

    telefone = next((m["from"] for m in mensagens if m.get("from")), "")
    return await atender(pool, grafo, telefone, "\n".join(textos))


async def atender_pessoa(fila, pool, grafo, pessoa: str, itens: list[dict]):
    try:
        # Primeira vez que vejo: espero um pouco para juntar mensagens seguidas.
        if itens[0]["Attributes"]["ApproximateReceiveCount"] == "1":
            for item in itens:
                await fila.devolver(item, ESPERA_S)
            return

        mensagens = [json.loads(item["Body"]) for item in itens]
        resposta = await responder(pool, grafo, mensagens)
        print(pessoa, "→", resposta)  # aqui entra o envio pelo WhatsApp

        # Apagar é sempre o último passo: se algo falhar antes, a mensagem volta.
        for item in itens:
            await fila.apagar(item)
    except Exception as e:
        print(f"Erro ao processar mensagem: {e}")


async def processar(fila, pool, grafo, itens: list[dict]):
    # Uma pessoa não espera a outra: em sequência, a última do lote
    # poderia passar dos 60 s de reserva e ser respondida duas vezes.
    await asyncio.gather(
        *(
            atender_pessoa(fila, pool, grafo, pessoa, itens_da_pessoa)
            for pessoa, itens_da_pessoa in separar_por_pessoa(itens).items()
        )
    )


async def main():
    fila = criar_fila()
    if fila is None:
        raise SystemExit("Fila não configurada: defina SQS_ENDPOINT_URL ou SQS_QUEUE_URL")

    pool = create_pool()
    await pool.open()
    grafo = criar_grafo(pool)
    print("worker no ar")
    try:
        while True:
            await processar(fila, pool, grafo, await fila.receber())
    finally:
        await pool.close()


if __name__ == "__main__":
    asyncio.run(main())

from langchain_core.runnables import RunnableConfig
from langgraph.checkpoint.postgres.aio import AsyncPostgresSaver
from langgraph.graph import END, START, MessagesState, StateGraph

from app.llm import get_llm

SYSTEM_PROMPT = (
    "Você é a consultora comercial do FoodCo para restaurantes parceiros. "
    "Responda em português, com frases curtas, usando só os dados do contexto."
)


def montar_contexto(parceiro: dict) -> str:
    pendencias = ", ".join(parceiro.get("pendencias_cadastro") or []) or "Nenhuma"
    return (
        f"Parceiro: {parceiro['nome']} ({parceiro['categoria']}, {parceiro['cidade']})\n"
        f"Lojas: {parceiro['num_lojas']}\n"
        f"Cadastro completo: {parceiro['cadastro_completo']}\n"
        f"Pendências: {pendencias}\n"
        f"Elegível: {parceiro['elegivel']}"
    )


def criar_grafo(pool):
    llm = get_llm()

    async def chamar_modelo(state: MessagesState, config: RunnableConfig):

        mensagens = [
            (
                "system",
                SYSTEM_PROMPT + "\n\n" + config["configurable"]["contexto_message"],
            )
        ] + state["messages"]
        resposta = await llm.ainvoke(mensagens)
        return {"messages": [resposta]}

    builder = StateGraph(MessagesState)
    builder.add_node("modelo", chamar_modelo)
    builder.add_edge(START, "modelo")
    builder.add_edge("modelo", END)

    checkpointer = AsyncPostgresSaver(pool)

    return builder.compile(checkpointer=checkpointer)

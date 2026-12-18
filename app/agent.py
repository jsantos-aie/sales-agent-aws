from langchain_core.runnables import RunnableConfig
from langgraph.checkpoint.postgres.aio import AsyncPostgresSaver
from langgraph.graph import END, START, MessagesState, StateGraph
from langchain_core.messages import AIMessage, SystemMessage, trim_messages
from langgraph.prebuilt import ToolNode, tools_condition
from app.llm import get_embedder, get_llm
from app.tools import criar_tools


SYSTEM_PROMPT = """
    Você é a consultora comercial do FoodCo para restaurantes parceiros.
    Responda em português, com frases curtas, usando só os dados do contexto.

    Utilize as seguintes ferramentas de acordo com os cenários descritos:
    - consultar_catalogo: use esta ferramenta quando o restaurante quiser saber quais produtos estão disponíveis.
    - playbook_objecoes: use esta ferramenta quando o restaurante apresentar uma objeção ao produto ou serviço.
    - registrar_proposta: use esta ferramenta quando o restaurante estiver pronto para fechar uma proposta.
    """


def montar_contexto(parceiro: dict) -> str:
    pendencias = ", ".join(parceiro.get("pendencias_cadastro") or []) or "Nenhuma"
    return (
        f"Parceiro: {parceiro['nome']} ({parceiro['categoria']}, {parceiro['cidade']})\n"
        f"Lojas: {parceiro['num_lojas']}\n"
        f"Cadastro completo: {parceiro['cadastro_completo']}\n"
        f"Pendências: {pendencias}\n"
        f"Elegível: {parceiro['elegivel']}"
    )


def criar_grafo(pool, llm=None, embedder=None, checkpointer=None):
    llm = llm or get_llm()
    embedder = embedder or get_embedder()
    checkpointer = checkpointer or AsyncPostgresSaver(pool)

    tools = criar_tools(pool, embedder)
    llm_com_tools = llm.bind_tools(tools)

    def checar_guardrails(state: MessagesState, config: RunnableConfig) -> dict:
        if config["configurable"].get("optout_em") is not None:
            return {
                "messages": [
                    AIMessage(
                        content="Opt-out do parceiro registrado. Fim do atendimento."
                    )
                ]
            }
        return {}

    def rotear_guardrail(state: MessagesState, config: RunnableConfig) -> str:
        if config["configurable"].get("optout_em") is not None:
            return END
        return "agente_vendas"

    async def agente_vendas(state: MessagesState, config: RunnableConfig):

        historico = trim_messages(
            state["messages"],
            max_tokens=2000,
            token_counter="approximate",
            strategy="last",
            start_on="human",
            allow_partial=False,
        )

        mensagens = [
            SystemMessage(content=SYSTEM_PROMPT),
            SystemMessage(content=config["configurable"]["contexto_message"]),
            *historico,
        ]

        resposta = await llm_com_tools.ainvoke(mensagens)
        return {"messages": [resposta]}

    """
    async def chamar_modelo(state: MessagesState, config: RunnableConfig):

        mensagens = [
            (
                "system",
                SYSTEM_PROMPT + "\n\n" + config["configurable"]["contexto_message"],
            )
        ] + state["messages"]
        resposta = await llm.ainvoke(mensagens)
        return {"messages": [resposta]} """

    builder = StateGraph(MessagesState)
    builder.add_node("checar_guardrail", checar_guardrails)
    builder.add_node("agente_vendas", agente_vendas)
    builder.add_node("tools", ToolNode(tools))
    builder.add_edge(START, "checar_guardrail")
    builder.add_conditional_edges(
        "checar_guardrail",
        rotear_guardrail,
        {"agente_vendas": "agente_vendas", END: END},
    )
    builder.add_conditional_edges("agente_vendas", tools_condition)
    builder.add_edge("tools", "agente_vendas")

    return builder.compile(checkpointer=checkpointer)

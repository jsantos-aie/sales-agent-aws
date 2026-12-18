import asyncio
import os
from typing import Protocol

from google import genai
from google.genai import types
from langchain_core.messages import AIMessage
from langchain_google_genai import ChatGoogleGenerativeAI

from app.config import (
    EMBEDDING_DIMS,
    EMBEDDING_MODEL,
    GEMINI_MODEL,
    GOOGLE_API_KEY,
    LLM_MAX_RETRIES,
    LLM_TIMEOUT_S,
)


class ModeloDeChat(Protocol):
    async def ainvoke(self, mensagens): ...
    def bind_tools(self, tools): ...


class Embedder(Protocol):
    async def embed(
        self, texto: str, task_type: str = "RETRIEVAL_QUERY"
    ) -> list[float]: ...


class GeminiEmbedder:
    def __init__(self):
        self.client = genai.Client(api_key=GOOGLE_API_KEY)

    async def embed(
        self, texto: str, task_type: str = "RETRIEVAL_QUERY"
    ) -> list[float]:
        resp = await self.client.aio.models.embed_content(
            model=EMBEDDING_MODEL,
            contents=texto,
            config=types.EmbedContentConfig(
                output_dimensionality=EMBEDDING_DIMS,
                task_type=task_type,
            ),
        )
        return list(resp.embeddings[0].values)


class FakeEmbedder:
    async def embed(
        self, texto: str, task_type: str = "RETRIEVAL_QUERY"
    ) -> list[float]:
        await asyncio.sleep(0.01)
        return [0.1] * EMBEDDING_DIMS


class FakeLLM:
    async def ainvoke(self, mensagens):
        await asyncio.sleep(0.05)
        return AIMessage(content="resposta do teste")

    def bind_tools(self, tools):
        return self


def get_llm() -> ModeloDeChat:
    if os.getenv("LLM_PROVIDER") == "fake":
        return FakeLLM()

    return ChatGoogleGenerativeAI(
        model=GEMINI_MODEL,
        google_api_key=GOOGLE_API_KEY,
        timeout=LLM_TIMEOUT_S,
        max_retries=LLM_MAX_RETRIES,
    )


def get_embedder() -> Embedder:
    provider = os.getenv("EMBEDDER_PROVIDER") or os.getenv("LLM_PROVIDER")
    if provider == "fake":
        return FakeEmbedder()
    return GeminiEmbedder()

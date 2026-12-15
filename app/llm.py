import os
import asyncio
from langchain_google_genai import ChatGoogleGenerativeAI
from langchain_core.messages import AIMessage
from app.config import GEMINI_MODEL, GOOGLE_API_KEY, LLM_TIMEOUT_S, LLM_MAX_RETRIES
from typing import Protocol

class ModeloDeChat(Protocol):
    async def ainvoke(self, mensagens):
        pass

class FakeLLM:
    async def ainvoke(self, mensagens):
        await asyncio.sleep(0.05)
        return AIMessage(content='resposta do teste')

def get_llm() -> ModeloDeChat:
    if os.getenv("LLM_PROVIDER") == "fake":
        return FakeLLM()

    return ChatGoogleGenerativeAI(
        model=GEMINI_MODEL,
        google_api_key=GOOGLE_API_KEY,
        timeout=LLM_TIMEOUT_S,
        max_retries=LLM_MAX_RETRIES,
    )
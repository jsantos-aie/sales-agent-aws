import asyncio
import hashlib, hmac
from psycopg_pool import AsyncConnectionPool, PoolTimeout
from app.agent import criar_grafo, montar_contexto
from app.db import buscar_parceiro, create_pool
from contextlib import asynccontextmanager
from fastapi import FastAPI, Request, HTTPException
from pydantic import BaseModel
from psycopg import OperationalError
from langchain_core.exceptions import ModelRateLimitError, ModelTimeoutError
from app.config import WHATSAPP_APP_SECRET, CHAT_TOKEN
from fastapi import Depends, Header

@asynccontextmanager
async def lifespan(app: FastAPI):
    pool = create_pool()
    await pool.open()
    app.state.pool = pool
    app.state.grafo = criar_grafo(app.state.pool)
    try:
        yield
    finally:
        await pool.close()
        
app = FastAPI(lifespan=lifespan)    


def assinatura_valida(corpo: bytes, assinatura: str, segredo: str) -> bool:
    if not segredo:
        return False

    esperado = "sha256=" + hmac.new(segredo.encode(), corpo, 
    hashlib.sha256).hexdigest()
    
    return hmac.compare_digest(esperado, assinatura or "")
        

@app.post("/webhook/whatsapp")
async def receber(request: Request):
    corpo = await request.body()
    
    if not assinatura_valida(corpo, request.headers.get("X-Hub-Signature-256", ""), 
    WHATSAPP_APP_SECRET):
        raise HTTPException(401, "assinatura inválida")
    
    evento = await request.json()
    
    resposta = await atender(app.state.pool, app.state.grafo, 
    evento["from"], evento["text"])
    
    return {"resposta": resposta}


@app.get("/healthz")
async def healthz():
    return {"ok": True}


async def verificar_token(authorization: str = Header("")):
    if not CHAT_TOKEN or not hmac.compare_digest(authorization.encode(),
     f"Bearer {CHAT_TOKEN}".encode()):
        raise HTTPException(401, "token inválido")


class ChatRequest(BaseModel):
    telefone: str
    texto: str

async def atender(pool: AsyncConnectionPool, grafo, telefone: str, texto: str) -> str:   
    
    try: 
        parceiro = await buscar_parceiro(pool, telefone)
        if not parceiro:
            return 'Parceiro não encontrado'
                    
        config = {"configurable": {"thread_id": f"parceiro-{parceiro['id']}", 
            "contexto_message": montar_contexto(parceiro)},
            "recursion_limit": 8}

        resultado = await grafo.ainvoke({"messages": [("user", texto)]},
                    config=config)
        
        return (resultado["messages"][-1].text or "").strip() or "Desculpe, não consegui responder agora"

    except (asyncio.TimeoutError, ModelTimeoutError):
        raise HTTPException(504, 'Gateway Timeout')
        
    except (OperationalError, PoolTimeout):
        raise HTTPException(503, 'Service Unavailable')
        
    except ModelRateLimitError:
        raise HTTPException(429, 'LLM Provider Exhausted', 
                            headers={"Retry-After": "3"})
        
    except HTTPException:
        raise

@app.post("/chat")
async def chat(request: Request, body: ChatRequest, _: None = Depends(verificar_token)):
    resposta = await atender(
        request.app.state.pool, request.app.state.grafo,
        body.telefone, body.texto)
            
    return {"resposta": resposta}
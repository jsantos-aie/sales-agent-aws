from psycopg_pool import AsyncConnectionPool
from app.agent import criar_grafo, montar_contexto
from app.db import buscar_parceiro, create_pool
from contextlib import asynccontextmanager
from fastapi import FastAPI, Request
from pydantic import BaseModel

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

@app.get("/healthz")
async def healthz():
    return {"ok": True}


async def atender(pool: AsyncConnectionPool, grafo, telefone: str, texto: str) -> str:   
    parceiro = await buscar_parceiro(pool, telefone)
    if not parceiro:
        return 'Parceiro não encontrado'
                
    config = {"configurable": {"thread_id": f'parceiro-{parceiro["id"]}', 
        "contexto_message": montar_contexto(parceiro)}}
        
    resultado = await grafo.ainvoke({"messages": [("user", texto)]},
                config=config)
     
    return resultado["messages"][-1].text

class ChatRequest(BaseModel):
    telefone: str
    texto: str

@app.post("/chat")
async def chat(request: Request, body: ChatRequest):
    resposta = await atender(
        request.app.state.pool,
        request.app.state.grafo,
        body.telefone,
        body.texto,
    )
    return {"resposta": resposta}
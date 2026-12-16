<div align="center">

# 🤖 Sales Agent — Agente Comercial Assíncrono na AWS

**API assíncrona em FastAPI + LangGraph com memória persistente em PostgreSQL (Supabase), adaptador de LLM testável (`Protocol` + `FakeLLM`) e deploy em container Docker não-root na AWS EC2.**

[![Python 3.12+](https://img.shields.io/badge/Python-3.12%2B-3776AB?style=for-the-badge&logo=python&logoColor=white)](https://www.python.org/)
[![uv](https://img.shields.io/badge/uv-Package_Manager-DE5FE9?style=for-the-badge&logo=astral&logoColor=white)](https://docs.astral.sh/uv/)
[![FastAPI](https://img.shields.io/badge/FastAPI-Async-009688?style=for-the-badge&logo=fastapi&logoColor=white)](https://fastapi.tiangolo.com/)
[![LangGraph](https://img.shields.io/badge/LangGraph-Stateful_Agent-1C3C3C?style=for-the-badge)](https://langchain-ai.github.io/langgraph/)
[![PostgreSQL](https://img.shields.io/badge/PostgreSQL-Supabase-4169E1?style=for-the-badge&logo=postgresql&logoColor=white)](https://www.postgresql.org/)
[![Gemini 2.5 Flash](https://img.shields.io/badge/LLM-Gemini_2.5_Flash-4285F4?style=for-the-badge&logo=google&logoColor=white)](https://ai.google.dev/)
[![Docker](https://img.shields.io/badge/Docker-Non--Root-2496ED?style=for-the-badge&logo=docker&logoColor=white)](https://www.docker.com/)
[![AWS EC2](https://img.shields.io/badge/AWS-EC2_t3.micro-FF9900?style=for-the-badge&logo=amazonaws&logoColor=white)](https://aws.amazon.com/ec2/)

[Visão Geral](#-visão-geral) • [Fluxo End-to-End](#-fluxo-de-execução-end-to-end) • [Segurança & Guardrails](#-segurança--guardrails-by-design) • [Endpoints](#-endpoints--estrutura-do-projeto) • [Como Rodar](#-como-rodar) • [Deploy AWS](#-deploy-na-aws-ec2--docker) • [Roadmap](#-roadmap)

</div>

---

## 🎯 Visão Geral

Este projeto resolve um problema real de **Engenharia de Software e IA Aplicada**: como tirar um agente conversacional de um script monolítico de notebook e transformá-lo em um **serviço web assíncrono, *stateless* em RAM, testável offline e pronto para rodar na nuvem**.

* **Runtime 100% Assíncrono & Lifecycle Limpo:** execução `async/await` ponta a ponta (`FastAPI`, `psycopg_pool`, `ainvoke`). O `lifespan` abre o pool de conexões e compila o grafo **1 única vez** no boot; em formato `exec` no Docker (`CMD ["uvicorn", ...]`), o Uvicorn atua como PID 1 e fecha o pool no `finally` ao receber `SIGTERM`.
* **Borda Segura & Resiliente:** autenticação `Bearer` (`POST /chat`) e assinatura HMAC `sha256` *fail-closed* (`POST /webhook/whatsapp`) comparadas com `hmac.compare_digest`, orçamento de timeout (`8s`, `2` retries → pior caso `28s < 30s` do Load Balancer), `recursion_limit: 8`, fallback para resposta vazia e semântica HTTP explícita (`429`, `503`, `504`).
* **Memória Persistente fora da RAM:** histórico persistido no PostgreSQL via `AsyncPostgresSaver` com `thread_id = parceiro-{id}` e contexto injetado por chamada em `RunnableConfig`. As tabelas de checkpoint nascem em script avulso (`migrate.py`), nunca durante o startup da API.
* **Desacoplamento & Testabilidade (DIP):** interface `ModeloDeChat(Protocol)` + `FakeLLM` (~50 ms offline via `LLM_PROVIDER=fake`) isolam o grafo do provedor Gemini para testes rápidos sem rede e sem custo de tokens.
* **Container Hardening & Deploy na AWS:** imagem enxuta `python:3.12-slim` instalada via `uv`, processo rodando como usuário não-root (`appuser`), `PYTHONUNBUFFERED=1` para logs imediatos, `.dockerignore` barrando `.env` e execução na AWS EC2 (`t3.micro`) protegida por Security Group `/32`.

---

## 🔄 Fluxo de Execução End-to-End

```mermaid
sequenceDiagram
    autonumber
    actor Client as Cliente HTTP (curl / Webhook)
    participant SG as AWS Security Group (/32)
    participant API as FastAPI + Uvicorn (PID 1)
    participant DB as Supabase Postgres
    participant Graph as LangGraph (StateGraph)
    participant LLM as LLM Adapter (Gemini / FakeLLM)

    rect rgba(59, 130, 246, 0.12)
        Note over API, DB: FASE 1 - Boot do Servidor (1x no lifespan)
        API->>DB: await pool.open() - AsyncConnectionPool (prepare_threshold=None)
        API->>Graph: criar_grafo(pool) compilado 1x com AsyncPostgresSaver(pool)
        API-->>API: Guarda pool e grafo em app.state e expoe GET /healthz
    end

    rect rgba(16, 185, 129, 0.12)
        Note over Client, DB: FASE 2 - Borda, Autenticacao e Validacao
        Client->>SG: POST /chat (Bearer) ou POST /webhook/whatsapp (HMAC sha256)
        SG->>API: Libera trafego apenas na porta 8000 (/32)
        API->>API: Valida Bearer token ou X-Hub-Signature-256 (fail-closed + compare_digest)
        alt Credencial ou assinatura invalida
            API-->>Client: 401 Unauthorized
        else Autenticado
            API->>API: Valida payload JSON com ChatRequest(BaseModel)
            API->>DB: buscar_parceiro - re.sub + len >= 10 + SELECT public.parceiros (%s)
            DB-->>API: Registro do parceiro (ou None)
        end
    end

    rect rgba(245, 158, 11, 0.12)
        Note over API, LLM: FASE 3 - Orquestracao, Timeout Budget e Resposta
        alt Parceiro nao encontrado
            API-->>Client: {"resposta": "Parceiro não encontrado"}
        else Erro de infra, timeout ou rate limit (em /chat)
            API-->>Client: 504 (Timeout) / 503 (DB/Pool) / 429 + Retry-After (Rate Limit)
        else Parceiro encontrado
            API->>Graph: montar_contexto(parceiro) e grafo.ainvoke(..., config com recursion_limit=8)
            Graph->>DB: aget_tuple(thread_id = parceiro-{id})
            DB-->>Graph: Historico persistido da thread
            Graph->>LLM: await llm.ainvoke([SystemMessage + contexto_message, *messages]) (8s, 2 retries)
            LLM-->>Graph: AIMessage com resposta do turno (ou fallback se vazia)
            Graph->>DB: aput() salva novo snapshot em public.checkpoints
            Graph-->>API: Estado atualizado
            API-->>Client: 200 OK {"resposta": "..."}
        end
    end

    Note over API, DB: Shutdown limpo: ao receber SIGTERM no PID 1, lifespan executa await pool.close()
```

---

## 🛡️ Segurança & Guardrails by Design

| Camada | Mecanismo Implementado | Proteção Garantida |
| :--- | :--- | :--- |
| **Autenticação na Borda (`app/api.py`)** | `Bearer` (`Depends(verificar_token)`) em `/chat` e HMAC `sha256` (`X-Hub-Signature-256`, *fail-closed* se segredo vazio) em `/webhook/whatsapp` com `hmac.compare_digest` | Bloqueia requisições não autorizadas com `401`, impede forjamento com segredo vazio e previne *timing attacks*. |
| **Orçamento de Tempo & Semântica HTTP (`app/config.py`, `app/api.py`)** | `LLM_TIMEOUT_S=8` e `LLM_MAX_RETRIES=2` (pior caso `28s < 30s` do LB), `recursion_limit: 8` na raiz do `config`, fallback para resposta vazia e `504` / `503` / `429` (`Retry-After: 3`) em `/chat` | Evita trabalho fantasma após corte do Load Balancer, trava loops do agente e sinaliza erros corretamente para o cliente/gateway. |
| **Contrato HTTP (`app/api.py`)** | `ChatRequest(BaseModel)` com `telefone: str` e `texto: str` | Rejeita payloads malformados com `422 Unprocessable Entity` antes de tocar no banco ou no modelo. |
| **Acesso a Dados (`app/db.py`)** | `re.sub(r"\D", "", telefone)`, recusa `len < 10`, schema `public.parceiros` e query parametrizada `%s` | Impede SQL injection, evita dependência de `search_path` e bloqueia lixo antes de abrir conexão do pool. |
| **Isolamento de Sessão (`app/api.py`, `app/agent.py`)** | `thread_id = f"parceiro-{parceiro['id']}"` canônico + `contexto_message` via `RunnableConfig` | Evita colisão/duplicação de memória por máscara de telefone e mantém o grafo único sem *closures* por cliente. |
| **Migração de Schema (`migrate.py`)** | `AsyncPostgresSaver.setup()` isolado em script avulso fora da API | Elimina *race condition* e *schema drift* quando múltiplas réplicas sobem juntas. |
| **Container (`Dockerfile`, `.dockerignore`)** | `USER appuser` (não-root), `CMD` em *exec form* (PID 1), `PYTHONUNBUFFERED=1`, `.env` no `.dockerignore` | Aplica menor privilégio, garante shutdown limpo (`SIGTERM`), impede perda de logs e nunca embute segredos na imagem. |
| **Rede & Segredos (AWS EC2)** | Security Group `/32` nas portas `22` e `8000`; `.env` fora do Git e da imagem Docker | Restringe acesso apenas ao IP autorizado e separa código versionado de credenciais de runtime. |

---

## 🔌 Endpoints & Estrutura do Projeto

| Método | Rota | Descrição | Retorno Esperado |
| :--- | :--- | :--- | :--- |
| `GET` | `/healthz` | Health check do serviço para validação de disponibilidade | `{"ok": true}` |
| `POST` | `/chat` | Autentica `Bearer`, consulta parceiro, carrega histórico e executa turno (`429`/`503`/`504` tratados) | `{"resposta": "..."}` |
| `POST` | `/webhook/whatsapp` | Valida assinatura HMAC `X-Hub-Signature-256` e encaminha evento para o agente (`401` se inválida) | `{"resposta": "..."}` |

```text
aws_deploy/
├── app/
│   ├── __init__.py      # Marca app como pacote Python
│   ├── config.py        # Variáveis de ambiente (.env / runtime), SUPABASE_ID e timeouts
│   ├── db.py            # AsyncConnectionPool e consulta parametrizada em public.parceiros
│   ├── llm.py           # Contrato ModeloDeChat (Protocol), FakeLLM e adaptador Gemini
│   ├── agent.py         # montar_contexto() e compilação única do grafo LangGraph
│   └── api.py           # lifespan, auth Bearer/HMAC, GET /healthz, POST /chat e POST /webhook/whatsapp
├── Dockerfile           # python:3.12-slim + uv + cache de camadas + appuser + Uvicorn PID 1
├── .dockerignore        # Bloqueia .env, .venv e artefatos locais do build
├── .env.example         # Contrato de variáveis de ambiente
├── migrate.py           # Criação avulsa das tabelas do checkpointer (1x)
├── pyproject.toml       # Dependências enxutas de runtime
├── uv.lock              # Lockfile determinístico das dependências
└── README.md
```

---

## 🚀 Como Rodar

### Pré-requisitos
* [`uv`](https://docs.astral.sh/uv/getting-started/installation/) e [Docker](https://www.docker.com/)
* Banco PostgreSQL (local ou Supabase)

### 1. Configurar variáveis de ambiente
```bash
cp .env.example .env
```

Pontos de atenção no `.env`:
* **Supabase Pooler:** preencha `DB_USER`, `DB_PASSWORD`, `DB_HOST`, `DB_PORT`, `DB_NAME` e `SUPABASE_ID` (`SEU_PROJETO_REF`).
* **Autenticação na borda:** defina `CHAT_TOKEN` (para o header `Authorization: Bearer` de `/chat`) e `WHATSAPP_APP_SECRET` (para a assinatura `X-Hub-Signature-256` de `/webhook/whatsapp`).
* **Modo offline sem custo:** use `LLM_PROVIDER=fake` para validar o pipeline com `FakeLLM` (~50 ms). Troque para `gemini` quando quiser usar `GOOGLE_API_KEY`.

### 2. Criar as tabelas do checkpointer (1 única vez)
```bash
uv run --with-requirements pyproject.toml python migrate.py
```

### 3. Executar localmente (com `uv` ou Docker)
```bash
# Opção A — direto com uv
uv sync
uv run uvicorn app.api:app --host 0.0.0.0 --port 8000

# Opção B — via Docker (espelho de produção)
docker build -t sales-agent-ifood .
docker run --rm --env-file .env -p 8000:8000 sales-agent-ifood
```

*(Se a porta `8000` já estiver em uso no host local, mapeie outra porta externa mantendo a `8000` no container: `-p 8001:8000`.)*

### 4. Testar os endpoints
```bash
curl http://localhost:8000/healthz
curl -X POST http://localhost:8000/chat \
  -H "Authorization: Bearer <CHAT_TOKEN>" \
  -H "Content-Type: application/json" \
  -d '{"telefone": "5511900000001", "texto": "Oi, qual o status do meu cadastro?"}'
```

---

## ☁️ Deploy na AWS (EC2 + Docker)

Fluxo mantendo o `.env` fora do Git e apenas em runtime no container da instância:

1. **Security Group da EC2:** liberar entrada apenas para o seu IP (`/32`) nas portas `22` (SSH) e `8000` (API).
2. **Setup inicial na instância EC2 (Ubuntu):**
```bash
sudo apt-get update && sudo apt-get install -y docker.io git
git clone https://github.com/jsantos-aie/sales-agent-aws.git aws_deploy
cd aws_deploy
# Crie o .env na EC2 (chmod 600 .env) com as variáveis de ambiente
sudo docker build -t sales-agent-ifood .
sudo docker run -d --restart unless-stopped --name sales-agent --env-file .env -p 8000:8000 sales-agent-ifood
```

3. **Atualizações após `git push`:**
```bash
cd ~/aws_deploy && git pull
sudo docker build -t sales-agent-ifood .
sudo docker stop sales-agent && sudo docker rm sales-agent
sudo docker run -d --restart unless-stopped --name sales-agent --env-file .env -p 8000:8000 sales-agent-ifood
```

4. **Validação remota:**
```bash
curl http://<IP_PUBLICO_EC2>:8000/healthz
curl -X POST http://<IP_PUBLICO_EC2>:8000/chat \
  -H "Authorization: Bearer <CHAT_TOKEN>" \
  -H "Content-Type: application/json" \
  -d '{"telefone": "5511900000001", "texto": "Oi"}'
```

> **FinOps:** ao encerrar os testes do dia, execute **Stop** na instância no console da AWS para zerar a cobrança de computação; como o container usa `--restart unless-stopped`, a API volta automaticamente ao dar **Start**.

---

## 🗺️ Roadmap

- [x] **Estágio 1 — Fundação & Deploy Inicial:** Event Loop livre, `lifespan`, grafo compilado 1x + `RunnableConfig`, `Protocol`/`FakeLLM`, Docker não-root e EC2 na AWS.
- [x] **Estágio 2 — Escala Horizontal & Borda:** autenticação `Bearer`/HMAC *fail-closed* com `hmac.compare_digest`, orçamento de timeout (`8s`, `2` retries → `28s < 30s`), `recursion_limit: 8`, fallback de resposta vazia e semântica HTTP (`429`/`503`/`504`) em `/chat`.
- [ ] **Estágio 3 — Dados, Pooler & Segurança:** dimensionamento de pool + Transaction Pooler, anti-IDOR determinístico nas tools, `ON CONFLICT` idempotente e SQL exato × RAG.
- [ ] **Estágio 4 — Filas, Debounce & Concorrência:** webhook desacoplado, lock distribuído com TTL + `owner_id`, debounce seguro (`WHERE id = ANY(%s)`), `ProcessPoolExecutor` e KEDA.
- [ ] **Estágio 5 — AI Gateway & Governança:** `trim_messages` com `start_on="human"`, roteamento híbrido + HITL, FinOps 80/20 + Circuit Breaker, OpenTelemetry + LGPD e Evals no CI.

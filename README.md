<div align="center">

# 🤖 Sales Agent — Agente Comercial Assíncrono na AWS

**Agente comercial em FastAPI + LangGraph (grafo híbrido com guardrails e tools), RAG híbrido no PostgreSQL (`tsvector`/GIN + `pgvector`/HNSW + RRF com fallback lexical), Anti-IDOR via `RunnableConfig`, idempotência atômica (`ON CONFLICT`) e deploy em Docker não-root na AWS EC2.**

[![Python 3.12+](https://img.shields.io/badge/Python-3.12%2B-3776AB?style=for-the-badge&logo=python&logoColor=white)](https://www.python.org/)
[![uv](https://img.shields.io/badge/uv-Package_Manager-DE5FE9?style=for-the-badge&logo=astral&logoColor=white)](https://docs.astral.sh/uv/)
[![FastAPI](https://img.shields.io/badge/FastAPI-Async-009688?style=for-the-badge&logo=fastapi&logoColor=white)](https://fastapi.tiangolo.com/)
[![LangGraph](https://img.shields.io/badge/LangGraph-Hybrid_Graph-1C3C3C?style=for-the-badge)](https://langchain-ai.github.io/langgraph/)
[![PostgreSQL + pgvector](https://img.shields.io/badge/PostgreSQL-pgvector_+_FTS-4169E1?style=for-the-badge&logo=postgresql&logoColor=white)](https://www.postgresql.org/)
[![Gemini 2.5 Flash](https://img.shields.io/badge/LLM-Gemini_2.5_Flash-4285F4?style=for-the-badge&logo=google&logoColor=white)](https://ai.google.dev/)
[![Docker](https://img.shields.io/badge/Docker-Non--Root-2496ED?style=for-the-badge&logo=docker&logoColor=white)](https://www.docker.com/)
[![AWS EC2](https://img.shields.io/badge/AWS-EC2_t3.micro-FF9900?style=for-the-badge&logo=amazonaws&logoColor=white)](https://aws.amazon.com/ec2/)

[Visão Geral](#-visão-geral) • [Arquitetura & Fluxo](#-arquitetura-do-grafo-e-fluxo-end-to-end) • [Segurança & Guardrails](#-segurança--guardrails-by-design) • [Trade-offs (Mini-ADRs)](#-decisões-de-arquitetura--trade-offs-mini-adrs) • [Estrutura](#-endpoints--estrutura-do-projeto) • [Como Rodar](#-como-rodar) • [Deploy AWS](#-deploy-na-aws-ec2--docker) • [Roadmap](#-roadmap)

</div>

---

## 🎯 Visão Geral

Este projeto demonstra como tirar um agente conversacional de vendas de um protótipo de notebook e estruturá-lo como um **serviço web assíncrono, *stateless* em RAM, com separação clara de responsabilidades e evoluindo rumo à produção (limitações conhecidas documentadas abaixo)**:

* **Runtime 100% Assíncrono & Lifecycle Limpo:** execução `async/await` ponta a ponta (`FastAPI`, `psycopg_pool` com `check_connection` e `max_lifetime=300`, `grafo.ainvoke` e `client.aio.models.embed_content`). O `lifespan` abre o pool e compila o grafo **1 única vez** no boot e fecha o pool no `finally`; o `Dockerfile` usa *exec form* (`CMD ["uvicorn", ...]`) para repassar `SIGTERM` ao PID 1 (teste de `docker stop` em container real ainda pendente).
* **Grafo Híbrido (Workflow Determinístico + ReAct):** o grafo começa no nó determinístico `checar_guardrail` (encerra conversas de parceiros com `optout_em` sem chamar o LLM) e só então roteia para `agente_vendas ⇄ ToolNode` com `trim_messages(..., strategy="last", start_on="human", allow_partial=False)` e separação entre `SYSTEM_PROMPT` estático e contexto dinâmico (estrutura preparada para Prompt Caching quando o prefixo atingir o mínimo do provedor — 2.048 tokens no Gemini 2.5).
* **Roteamento de Dados (SQL Exato × RAG Híbrido no PostgreSQL):** preços, mensalidades, comissões e taxas saem de **SQL exato** (`consultar_catalogo` em `public.produtos`), enquanto objeções comerciais usam **busca híbrida** (`playbook_objecoes` em `public.playbook_objecoes`) combinando `tsvector`/GIN (pesos `A`/`B`) + `pgvector`/HNSW (distância de cosseno com threshold `<= 0.40`, testada manualmente no Supabase) fundidos por **RRF (`k=60`)**, com **fallback lexical automático** em erro ou travamento (`EMBED_TIMEOUT_S = 3` no embedding) usando `OR` (`|`) + fallback para `tipo = 'outro'` (`10/12` frases medidas no CI/Postgres descartável; regra de volta se falsos positivos > 20%).
* **Anti-IDOR, Regras Puras & Idempotência Atômica:** `registrar_proposta(produto_codigo, config: RunnableConfig)` oculta `config` do schema JSON enviado ao LLM — o `parceiro_id` é sempre injetado pelo servidor. A elegibilidade é validada em funções puras (`validar_parceiro_para_proposta`, `montar_valores_produto`) e a escrita grava snapshot `valores jsonb` com `INSERT ... ON CONFLICT (chave_idempotencia) DO NOTHING RETURNING ...`, usando a data no fuso `America/Sao_Paulo` (`data_brasilia`) na chave e token opaco (`secrets.token_urlsafe(16)`) no `link` sem expor o `parceiro_id`.
* **Borda Segura & Orçamento de Timeout:** autenticação `Bearer` (`POST /chat`) e assinatura HMAC `sha256` *fail-closed* (`POST /webhook/whatsapp`) comparadas em tempo constante (`hmac.compare_digest`), `ChatRequest.texto` limitado com `Field(min_length=1, max_length=2000)` (`422`), `LLM_TIMEOUT_S=10`, `LLM_MAX_RETRIES=1` (total de tentativas na `google-genai`: `1` = sem repetição), `TURN_TIMEOUT_S = 25` (`asyncio.timeout(TURN_TIMEOUT_S)` em volta de `grafo.ainvoke`), `recursion_limit: 8` na raiz do `config`, `GraphRecursionError` retornando resposta útil em texto (`200`), fallback para resposta vazia e tradução HTTP medida contra servidor local falso com o cliente real (`httpx2.TimeoutException` → `504`, `ModelAPIError`/5xx e banco/pool → `503`, `ModelRateLimitError` → `429` com `Retry-After: 3`, pedido inválido `400` do provedor → `500`).
* **Inversão de Dependência & Desacoplamento (DIP):** contratos `Protocol` (`ModeloDeChat` e `Embedder`) com `FakeLLM` e `FakeEmbedder` (`EMBEDDER_PROVIDER` com fallback para `LLM_PROVIDER`) e `criar_grafo(pool, llm=None, embedder=None, checkpointer=None)` compatível com `MemorySaver()`.
* **Observabilidade, Testes & CI:** rota `GET /readyz` independente de `/healthz`, log JSON estruturado por turno emitido no `StreamHandler` em nível `INFO` (`versao_prompt`, `duracao_ms`, `chamadas_llm`, `tokens_entrada`, `tokens_saida`, `tools_usadas`, `resultado` — sem telefone nem texto), suíte `uv run pytest` (`29 passed`: 24 offline com servidor HTTP local imitando o Gemini e fila falsa + 5 em Postgres 17 descartável) rodando automaticamente no GitHub Actions CI (`.github/workflows/ci.yml`).

---

## 🔄 Arquitetura do Grafo e Fluxo End-to-End

### Grafo Híbrido (`app/agent.py`)

```mermaid
flowchart LR
    START((START)) --> GUARD["checar_guardrail\n(Determinístico, sem LLM)\nVerifica optout_em"]
    GUARD -->|"opt-out ativo"| END_OPT((END))
    GUARD -->|"liberado"| AGENT["agente_vendas\ntrim_messages(start_on='human')\nPrefixo fixo + contexto separados"]
    AGENT -->|"tools_condition: tool_calls"| TOOLS["ToolNode\n1. consultar_catalogo (SQL exato)\n2. playbook_objecoes (RAG híbrido + fallback)\n3. registrar_proposta (Anti-IDOR + ON CONFLICT)"]
    TOOLS --> AGENT
    AGENT -->|"tools_condition: resposta final"| END_OK((END))
```

### Fluxo HTTP Completo

```mermaid
sequenceDiagram
    autonumber
    actor Client as Cliente HTTP (curl / Webhook)
    participant SG as AWS Security Group (/32)
    participant API as FastAPI + Uvicorn (PID 1)
    participant DB as Supabase Postgres (pgvector + FTS)
    participant Graph as LangGraph (Grafo Híbrido)
    participant LLM as Adapters IA (Gemini / Fake)

    rect rgba(59, 130, 246, 0.12)
        Note over API, DB: FASE 1 - Boot do Servidor (1x no lifespan)
        API->>DB: await pool.open() - AsyncConnectionPool (prepare_threshold=None, max_lifetime=300)
        API->>Graph: criar_grafo(pool) com 3 tools (closure) e AsyncPostgresSaver(pool)
        API-->>API: Guarda pool e grafo em app.state e expoe GET /healthz e GET /readyz
    end

    rect rgba(16, 185, 129, 0.12)
        Note over Client, DB: FASE 2 - Borda, Autenticacao e Identidade Canonica
        Client->>SG: POST /chat (Bearer) ou POST /webhook/whatsapp (HMAC sha256)
        SG->>API: Libera trafego apenas na porta 8000 (/32)
        API->>API: Valida Bearer ou X-Hub-Signature-256 sobre request.body() (fail-closed + compare_digest)
        alt Credencial ou assinatura invalida
            API-->>Client: 401 Unauthorized
        else Autenticado
            API->>DB: buscar_parceiro - re.sub + len >= 10 + SELECT public.parceiros (%s)
            DB-->>API: Registro do parceiro (ou None)
        end
    end

    rect rgba(245, 158, 11, 0.12)
        Note over API, LLM: FASE 3 - Orquestracao Hibrida, Tools e Semantica HTTP
        alt Parceiro nao encontrado
            API-->>Client: {"resposta": "Parceiro não encontrado"}
        else Erro de infra, timeout ou rate limit
            API-->>Client: 504 (Timeout) / 503 (DB/Pool ou Gemini 5xx) / 429 + Retry-After: 3 (Rate Limit)
        else Parceiro encontrado
            API->>Graph: grafo.ainvoke(..., config com thread_id, parceiro_id, optout_em e recursion_limit=8) sob asyncio.timeout(25)
            Graph->>DB: aget_tuple(thread_id = parceiro-{id})
            alt optout_em preenchido
                Graph-->>API: Encerra em checar_guardrail sem chamar LLM
            else Liberado
                Graph->>LLM: agente_vendas envia [SYSTEM_PROMPT, contexto, *historico_trimado] (10s, max_retries=1 total)
                opt LLM solicita tool
                    Graph->>DB: consultar_catalogo / playbook_objecoes (RRF ou fallback) / registrar_proposta (ON CONFLICT)
                    DB-->>Graph: Resultado JSON serializado
                    Graph->>LLM: Gera resposta final com dados exatos
                end
                Graph->>DB: aput() persiste snapshot em public.checkpoints
                Graph-->>API: Resposta extraida via .text (com fallback se vazia)
            end
            API-->>Client: 200 OK {"resposta": "..."}
        end
    end

    Note over API, DB: Shutdown no lifespan: ao encerrar o processo com SIGTERM, lifespan executa await pool.close()
```

---

## 🛡️ Segurança & Guardrails by Design

| Camada | Mecanismo Implementado | Proteção Garantida |
| :--- | :--- | :--- |
| **Autenticação na Borda (`app/api.py`)** | `Bearer` (`Depends(verificar_token)`) em `/chat` e HMAC `sha256` (`X-Hub-Signature-256`, *fail-closed* se segredo vazio) sobre `await request.body()` em `/webhook/whatsapp` com `hmac.compare_digest` | Bloqueia requisições não autorizadas com `401`, impede forjamento com segredo vazio e previne *timing attacks*. |
| **Anti-IDOR nas Tools (`app/tools.py`)** | `config: RunnableConfig` importado em runtime na assinatura de `registrar_proposta` | O `@tool` remove `config` do schema JSON enviado ao LLM (`produto_codigo` é o único argumento visível); o `parceiro_id` vem exclusivamente do servidor. |
| **Guardrail Determinístico (`app/agent.py`)** | Nó `checar_guardrail` + `rotear_guardrail` antes de `agente_vendas` | Bloqueia parceiros com `optout_em` em código (imune a *prompt injection* e sem custo de LLM). |
| **Idempotência & Auditoria (`app/db.py`)** | `validar_parceiro_para_proposta`, `montar_valores_produto` (snapshot `jsonb`), `data_brasilia` (`America/Sao_Paulo`), `link` com `secrets.token_urlsafe(16)` e `INSERT ... ON CONFLICT (chave_idempotencia) DO NOTHING RETURNING ...` | Elimina duplicidade sob cliques/retries paralelos (mesmo entre 20:59 e 21:01 BRT), não expõe `parceiro_id` na URL e preserva os valores comerciais vigentes na data da proposta. |
| **RAG Híbrido & Fallback (`app/db.py`, `app/tools.py`)** | CTEs `lex` (`tsvector`/GIN) + `sem` (`pgvector`/HNSW com `<= max_dist`) + `FULL OUTER JOIN USING(id)` + RRF (`k=60`) + `asyncio.timeout(3)` + `except Exception: vetor = None` | Evita lixo no prompt quando nada passa no threshold e degrada automaticamente para busca lexical em erro ou travamento do embedding (> 3 s). |
| **Memória & Prefixo Fixo (`app/agent.py`)** | `trim_messages(..., strategy="last", start_on="human", allow_partial=False)` + `SystemMessage` estático separado do contexto | Evita `ToolMessage` órfã (HTTP 400 na API do LLM) e mantém o prefixo fixo no topo (estrutura pronta para Prompt Caching quando atingir 2.048 tokens no Gemini 2.5; hoje ~370 tokens). |
| **Orçamento de Tempo & HTTP (`app/config.py`, `app/api.py`)** | `ChatRequest.texto` (`min_length=1, max_length=2000`), `LLM_TIMEOUT_S=10`, `LLM_MAX_RETRIES=1` (total de tentativas), `TURN_TIMEOUT_S = 25` no turno, `recursion_limit: 8`, `GraphRecursionError` retornando texto (`200`), fallback para resposta vazia e tratamento HTTP (`httpx2.TimeoutException` → `504`, `ModelAPIError`/DB/Pool → `503`, `ModelRateLimitError` → `429` + `Retry-After: 3`) | Recusa entradas gigantes com `422`, evita `500` em timeouts/5xx reais do Gemini e em loops de tool, e corta o turno com `504` se estourar o teto. |
| **Pool & Container (`app/db.py`, `Dockerfile`)** | `prepare_threshold=None`, `check_connection`, `max_lifetime=300`, `USER appuser`, `CMD` em *exec form* (PID 1), `tzdata`, `uv.lock`, `.env` no `.dockerignore` | Compatível com Supabase Transaction Pooler, recicla conexões ociosas e aplica menor privilégio. Build atualizado (`uv.lock` + `tzdata`) e `SIGTERM` em container real ainda não testados no Docker daemon. |

---

## 🧭 Decisões de Arquitetura & Trade-offs (Mini-ADRs)

| Decisão | Por que foi escolhida | Trade-off assumido | Gatilho para evoluir |
| :--- | :--- | :--- | :--- |
| **Monólito Modular em Docker/EC2 + Postgres** | 1 time, deploy rápido, fronteiras limpas por módulo (`config/db/llm/tools/agent/api`) e baixo custo operacional | Sem escala independente por módulo. O webhook já passa por fila + worker; no `/chat`, se o processo cair no meio de um turno, commits já feitos no Postgres (`propostas`, `checkpoints`) sobrevivem, mas a conexão HTTP fecha, o retry em memória morre e o turno não é retomado | Usar `mensagens_recebidas` para não responder duas vezes (o SQS FIFO só deduplica por 5 minutos) antes de prometer entrega garantida em queda ou alto volume |
| **SQL exato para preços × RAG híbrido para objeções** | Preço e comissão têm tolerância zero a erro; objeções exigem captura de sinônimos e termos exatos | Exige manter dois caminhos de leitura distintos e re-indexar `embedding` ao trocar o modelo de embedding | Adicionar Reranker cross-encoder ou motor dedicado (OpenSearch) quando a base passar de dezenas de milhares de trechos ou p95 > 200 ms |
| **`LLM_TIMEOUT_S=10`, `LLM_MAX_RETRIES=1` e `asyncio.timeout(25)`** | O Gemini 2.5 Flash rejeita deadlines `< 10s` com HTTP 400; na biblioteca `google-genai`, `max_retries` é o **total de tentativas** (`1` = 1 tentativa, sem repetição; `2` = 1 tentativa + 1 repetição) | Sem repetição automática quando `LLM_MAX_RETRIES=1`; com `2` e múltiplas tools, a soma `consultas × tentativas × timeout` passa de 30 s, exigindo o corte total de `25s` no turno | Adotar streaming (SSE) para chat web ou processamento assíncrono via fila + worker em WhatsApp de alto volume |
| **`RunnableConfig` para `parceiro_id`** | Move autorização de "instrução no prompt" para contrato em código verificado no JSON Schema da tool | Exige resolver a identidade na borda (`api.py`) antes de invocar o grafo | Evoluir para defesa contra *indirect prompt injection* (separação plano de controle × plano de dados) quando o agente ler conteúdo externo não confiável |
| **`ON CONFLICT` + data de Brasília + snapshot `valores jsonb`** | Garante idempotência atômica no Postgres (`America/Sao_Paulo`, evitando virada às 21h BRT), URL opaca sem `parceiro_id` e auditoria histórica imutável dos valores ofertados | Chave diária (`parceiro:produto:data`) limita a 1 proposta por produto/dia | Adotar `Idempotency-Key` ponta a ponta e padrão Saga ao integrar APIs externas de faturamento/CRM |

---

## 🔌 Endpoints & Estrutura do Projeto

| Método | Rota | Descrição | Retorno Esperado |
| :--- | :--- | :--- | :--- |
| `GET` | `/healthz` | Liveness check do processo HTTP | `{"ok": true}` |
| `GET` | `/readyz` | Readiness check: executa `SELECT 1` no Postgres (`timeout(2)`); retorna `503` se o banco estiver fora | `{"ok": true}` ou `503` |
| `POST` | `/chat` | Autentica `Bearer`, valida `texto` (`1..2000`), consulta parceiro, carrega memória e executa grafo híbrido (`422`/`429`/`503`/`504` tratados; `GraphRecursionError` retorna texto em `200`) | `{"resposta": "..."}` |
| `POST` | `/webhook/whatsapp` | Valida assinatura HMAC `X-Hub-Signature-256` (*fail-closed*), abre o evento da Meta e põe **todas** as mensagens na fila SQS FIFO; ignora `statuses` e `system` (`401` se a assinatura for inválida, `503` sem fila configurada) | `{"status": "na fila"}` |

```text
aws_deploy/
├── .github/workflows/
│   └── ci.yml               # CI: Postgres 17 + uv sync --frozen + uv run pytest
├── app/
│   ├── __init__.py          # Marca app como pacote Python
│   ├── config.py            # Variáveis de ambiente (.env / runtime), modelos, pool e timeouts
│   ├── db.py                # AsyncConnectionPool, SQL exato, RAG híbrido (RRF), regras puras e ON CONFLICT
│   ├── llm.py               # Contratos ModeloDeChat e Embedder (Protocol), adaptadores Gemini e Fakes
│   ├── tools.py             # Factory criar_tools(pool, embedder): catálogo, objeções (fallback) e proposta (Anti-IDOR)
│   ├── agent.py             # Grafo híbrido (checar_guardrail -> agente_vendas <-> ToolNode), trim_messages e prefixo fixo
│   ├── fila.py              # FilaSQS (enviar, receber, apagar, devolver) e criação das filas locais (entrada.fifo + DLQ)
│   ├── worker.py            # Lê a fila, junta mensagens seguidas da mesma pessoa e chama atender()
│   └── api.py               # lifespan, auth Bearer/HMAC, /healthz, /readyz, log JSON por turno, /chat, /webhook/whatsapp e tradução HTTP
├── sql/
│   ├── 000_schema_inicial.sql   # Tabelas base reproduzíveis (parceiros, produtos, propostas, playbook_objecoes, mensagens)
│   ├── 001_rag_hibrido.sql      # Extensão vector, tsv gerado (pesos A/B), GIN, HNSW e índice parcial de debounce
│   └── 002_seed_exemplo.sql     # Massa fictícia (FoodCo) idempotente + setval para reprodução local
├── tests/
│   ├── conftest.py              # Fixtures offline (servidor HTTP falso Gemini e TestClient)
│   ├── test_api_offline.py      # 15 testes sem rede nem banco (401/HMAC/422/429/503/504, timeout turno/embed, fallback vazio, opt-out, Anti-IDOR, /readyz, log JSON, migrate)
│   ├── test_fila_worker.py      # 9 testes do webhook com fila e do worker (lote, statuses, sem telefone, agrupamento, erro isolado)
│   └── test_db_integracao.py    # 5 testes em Postgres 17 descartável (fuso, concorrência, busca OR, /readyz, setval)
├── Dockerfile               # python:3.12-slim + tzdata + uv sync --frozen --no-dev + appuser + Uvicorn PID 1 (docker build pendente de teste)
├── .dockerignore            # Bloqueia .env, .venv e artefatos locais do build
├── .env.example             # Contrato completo de variáveis de ambiente
├── migrate.py               # Criação avulsa das tabelas do AsyncPostgresSaver (alinhado ao SUPABASE_ID)
├── simular_mensagem.py      # Imita a Meta: assina e envia mensagens ao webhook local
├── indexar_playbook.py      # Script avulso de indexação de embeddings (RETRIEVAL_DOCUMENT) no playbook
├── pyproject.toml           # Dependências explícitas de runtime e dev (pytest)
├── uv.lock                  # Lockfile travado no CI e no Dockerfile
└── README.md
```

---

## 🚀 Como Rodar

### Pré-requisitos
* [`uv`](https://docs.astral.sh/uv/getting-started/installation/) e [Docker](https://www.docker.com/)
* Banco PostgreSQL 16+ com `pgvector` (local ou Supabase)

### 1. Configurar variáveis de ambiente
```bash
cp .env.example .env
```
* **Banco:** preencha `DB_HOST`, `DB_PORT`, `DB_NAME`, `DB_USER` e `DB_PASSWORD`. Preencha `SUPABASE_ID` apenas ao usar o pooler multi-tenant do Supabase (deixe vazio em Postgres padrão), ou defina `DATABASE_URL` diretamente.
* **Autenticação:** defina `CHAT_TOKEN` (para `/chat`) e `WHATSAPP_APP_SECRET` (para `/webhook/whatsapp`).
* **Provedores de IA:** use `LLM_PROVIDER=fake` e `EMBEDDER_PROVIDER=fake` para rodar sem custo de tokens; troque para `gemini` com `GOOGLE_API_KEY` para inferência real.

### 2. Preparar o banco de dados (ordem *Expand-and-Contract*)
Execute os scripts SQL no seu PostgreSQL / Supabase SQL Editor:
1. `sql/000_schema_inicial.sql` *(tabelas base)*
2. `sql/001_rag_hibrido.sql` *(pgvector, coluna gerada `tsv`, índices GIN, HNSW e índice parcial)*
3. `sql/002_seed_exemplo.sql` *(opcional — dados fictícios da FoodCo para teste local)*

Em seguida, crie as tabelas do checkpointer e indexe os embeddings do playbook:
```bash
uv sync
uv run python migrate.py
uv run python indexar_playbook.py
```

### 3. Executar localmente (`uv` ou Docker)
```bash
# Opção A — direto com uv
uv run uvicorn app.api:app --host 0.0.0.0 --port 8000

# Opção B — via Docker (espelho de produção)
docker build -t sales-agent-aws .
docker run --rm --env-file .env -p 8000:8000 sales-agent-aws
```

#### Webhook com fila (local)
O `/chat` funciona sem fila. Já o `/webhook/whatsapp` precisa da fila e do worker. Localmente, o ElasticMQ faz o papel do SQS:
```bash
docker run -d --name sqs-local -p 9324:9324 softwaremill/elasticmq-native
# no .env: SQS_ENDPOINT_URL=http://localhost:9324

uv run uvicorn app.api:app --port 8000            # terminal 1
uv run python -m app.worker                       # terminal 2
uv run python simular_mensagem.py "oi" "tá caro"  # terminal 3
```
A resposta aparece no terminal do worker: o envio pelo WhatsApp ainda não existe. Na AWS, use `SQS_QUEUE_URL` com uma fila já criada; o código não cria filas lá.

### 4. Rodar os testes (sem tocar no Supabase)
```bash
uv run pytest -v
```
Executa os 29 testes (24 offline, com servidor HTTP local imitando o Gemini e fila falsa + 5 contra um Postgres 17 descartável).

### 5. Testar os 3 fluxos principais
```bash
# Health e Readiness checks
curl http://localhost:8000/healthz
curl http://localhost:8000/readyz

# 1. Catálogo exato (SQL em public.produtos)
curl -X POST http://localhost:8000/chat \
  -H "Authorization: Bearer <CHAT_TOKEN>" \
  -H "Content-Type: application/json" \
  -d '{"telefone": "5511900000001", "texto": "Quanto custa o Destaque na Busca?"}'

# 2. Objeção comercial (RAG híbrido + fallback lexical)
curl -X POST http://localhost:8000/chat \
  -H "Authorization: Bearer <CHAT_TOKEN>" \
  -H "Content-Type: application/json" \
  -d '{"telefone": "5511900000001", "texto": "Tá caro, tenho medo de pagar por clique e ficar preso em fidelidade"}'

# 3. Registro de proposta (Anti-IDOR + ON CONFLICT + snapshot jsonb)
curl -X POST http://localhost:8000/chat \
  -H "Authorization: Bearer <CHAT_TOKEN>" \
  -H "Content-Type: application/json" \
  -d '{"telefone": "5511900000001", "texto": "Quero fechar, pode registrar a proposta do destaque_busca pra mim!"}'
```

---

## ☁️ Deploy na AWS (EC2 + Docker)

Fluxo mantendo o `.env` fora do Git e apenas em runtime no container da instância:

1. **Security Group da EC2:** liberar entrada apenas para o seu IPv4 (`/32`) nas portas `22` (SSH) e `8000` (API).
2. **Setup inicial na instância EC2 (Ubuntu):**
```bash
sudo apt-get update && sudo apt-get install -y docker.io git
git clone https://github.com/jsantos-aie/sales-agent-aws.git aws_deploy
cd aws_deploy
# Crie o .env na EC2 (chmod 600 .env) com as variáveis de produção
sudo docker build -t sales-agent-aws .
sudo docker run -d --restart unless-stopped --name sales-agent --env-file .env -p 8000:8000 sales-agent-aws
```

3. **Atualizações após `git push`:**
```bash
cd ~/aws_deploy && git pull
sudo docker build -t sales-agent-aws .
sudo docker stop sales-agent && sudo docker rm sales-agent
sudo docker run -d --restart unless-stopped --name sales-agent --env-file .env -p 8000:8000 sales-agent-aws
```

> **FinOps:** ao encerrar os testes do dia, execute **Stop** na instância no console da AWS para zerar a cobrança de computação; como o container usa `--restart unless-stopped`, a API volta automaticamente ao dar **Start** (atualize o IP público e a regra `/32` do Security Group se o seu IP mudar).

---

## ✅ O que está provado × O que ainda não foi testado

| Situação | Itens |
| :--- | :--- |
| **Provado rodando (`uv run pytest -v` — 29 testes locais; os 20 anteriores também no CI)** | Webhook com fila e worker (várias mensagens por evento, sem telefone, agrupamento, erro isolado por pessoa), `401` Bearer e HMAC *fail-closed*, `422` tamanho do texto, `429`/`503`/`504`/`400→500` com cliente real do Gemini contra servidor local, corte de timeout total do turno (`TURN_TIMEOUT_S`), embedding lento caindo no fallback lexical (`EMBED_TIMEOUT_S`), `GraphRecursionError` → `200`, resposta vazia → fallback, opt-out sem chamar LLM, Anti-IDOR no schema da tool, `/healthz` vs `/readyz` (banco no ar e fora), log JSON estruturado no servidor (`StreamHandler` + `INFO`) sem PII, 20 propostas paralelas = 1, virada do dia em Brasília (`20:59`/`21:01`/`00:01 BRT`), link sem `parceiro_id`, busca lexical `OR` + fallback `outro` (`10/12`), `setval` no seed e `SUPABASE_ID` no `migrate.py`. |
| **Não testado no CI (ou ainda pendente)** | Chamadas ao Gemini real, busca vetorial `pgvector`/HNSW com embeddings reais (testada apenas manualmente no Supabase), `docker build` com `uv.lock`/`tzdata`, `docker stop` / `SIGTERM` em container real, SQS real da AWS (a fila foi testada com ElasticMQ, fora do CI), envio da resposta pelo WhatsApp e evento real vindo da Meta. |

---

## 🗺️ Roadmap

- [x] **Fase 1 — Borda, Erros Reais & Regras de Domínio:** autenticação `Bearer` e HMAC *fail-closed* com `hmac.compare_digest`, `LLM_TIMEOUT_S=10`, `LLM_MAX_RETRIES=1` (total de tentativas), `TURN_TIMEOUT_S=25`, `EMBED_TIMEOUT_S=3`, `max_length=2000`, `GraphRecursionError` → texto (`200`), resposta vazia → fallback, semântica HTTP medida com cliente real (`429`/`503`/`504`), grafo híbrido (`checar_guardrail` + `agente_vendas ⇄ ToolNode` + `trim_messages`), Anti-IDOR via `RunnableConfig`, `data_brasilia` na chave, `link` opaco sem `parceiro_id` e `ON CONFLICT` idempotente com snapshot `jsonb`.
- [x] **Fase 2 — Testes, Observabilidade & CI:** `uv run pytest` (`29 passed`: 24 offline + 5 em Postgres 17 descartável), `/readyz` independente de `/healthz`, log JSON por turno emitido no `uvicorn` (`versao_prompt`, `duracao_ms`, `chamadas_llm`, tokens, `tools_usadas`, `resultado` — sem telefone nem texto), busca lexical `OR` + fallback `outro` (`10/12`), `setval` no seed, `migrate.py` alinhado ao `SUPABASE_ID` e GitHub Actions CI verde.
- [ ] **Pendências de empacotamento e capacidade:** validar `docker build` com `uv.lock` + `tzdata`, `docker stop --time 30`, conta de conexões (`réplicas × POOL_MAX_SIZE` contando deploy) e teste automatizado com `pgvector`.
- [ ] **Fase 3 — Mensageria Assíncrona, Concorrência & Evals (em andamento):** *feito e testado* — `app/fila.py` (SQS FIFO com `MessageGroupId`, `MessageDeduplicationId` e DLQ após 5 tentativas), webhook devolvendo `503` sem fila, `app/worker.py` (debounce de `5s`, agrupamento por pessoa, erro isolado, áudio sem LLM e paralelismo entre conversas — 9 testes em `tests/test_fila_worker.py`). *Falta:* envio real pela API do WhatsApp, teste no SQS real da AWS, graceful shutdown (`SIGTERM`) no worker, reparo de histórico após queda em tool e suíte de Evals (20+ conversas medidas por versão).
- [ ] **Fase 4 — Operação em Escala:** ADRs debatidos, custo/SLO medidos pelos logs reais e troca de modelo de embedding sem indisponibilidade.

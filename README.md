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

Este projeto demonstra como tirar um agente conversacional de vendas de um protótipo de notebook e estruturá-lo como um **serviço web assíncrono, *stateless* em RAM, com separação clara de responsabilidades e pronto para rodar na nuvem**:

* **Runtime 100% Assíncrono & Lifecycle Limpo:** execução `async/await` ponta a ponta (`FastAPI`, `psycopg_pool` com `check_connection` e `max_lifetime=300`, `grafo.ainvoke` e `client.aio.models.embed_content`). O `lifespan` abre o pool e compila o grafo **1 única vez** no boot; no Docker em formato `exec` (`CMD ["uvicorn", ...]`), o Uvicorn roda como PID 1 e fecha o pool limpo no `finally` ao receber `SIGTERM`.
* **Grafo Híbrido (Workflow Determinístico + ReAct):** o grafo começa no nó determinístico `checar_guardrail` (encerra conversas de parceiros com `optout_em` sem chamar o LLM) e só então roteia para `agente_vendas ⇄ ToolNode` com `trim_messages(..., strategy="last", start_on="human", allow_partial=False)` e separação entre `SYSTEM_PROMPT` estático e contexto dinâmico para favorecer **Prompt Caching (KV Cache)**.
* **Roteamento de Dados (SQL Exato × RAG Híbrido no PostgreSQL):** preços, mensalidades, comissões e taxas saem de **SQL exato** (`consultar_catalogo` em `public.produtos`), enquanto objeções comerciais usam **busca híbrida** (`playbook_objecoes` em `public.playbook_objecoes`) combinando `tsvector`/GIN (pesos `A`/`B`) + `pgvector`/HNSW (distância de cosseno com threshold `<= 0.40`) fundidos por **RRF (`k=60`)**, com **fallback lexical automático** se a API de embeddings estiver indisponível.
* **Anti-IDOR, Regras Puras & Idempotência Atômica:** `registrar_proposta(produto_codigo, config: RunnableConfig)` oculta `config` do schema JSON enviado ao LLM — o `parceiro_id` é sempre injetado pelo servidor. A elegibilidade é validada em funções puras (`validar_parceiro_para_proposta`, `montar_valores_produto`) e a escrita grava snapshot `valores jsonb` com `INSERT ... ON CONFLICT (chave_idempotencia) DO NOTHING RETURNING ...`.
* **Borda Segura & Orçamento de Timeout:** autenticação `Bearer` (`POST /chat`) e assinatura HMAC `sha256` *fail-closed* (`POST /webhook/whatsapp`) comparadas em tempo constante (`hmac.compare_digest`), timeout calibrado ao mínimo real do Gemini 2.5 (`LLM_TIMEOUT_S=10`, `LLM_MAX_RETRIES=1`), `recursion_limit: 8` na raiz do `config`, fallback para resposta vazia e tradução explícita de falhas para `429` (`Retry-After: 3`), `503` e `504`.
* **Inversão de Dependência & Desacoplamento (DIP):** contratos `Protocol` (`ModeloDeChat` e `Embedder`) com `FakeLLM` e `FakeEmbedder` (`EMBEDDER_PROVIDER` com fallback para `LLM_PROVIDER`) e `criar_grafo(pool, llm=None, embedder=None, checkpointer=None)` compatível com `MemorySaver()`.

---

## 🔄 Arquitetura do Grafo e Fluxo End-to-End

### Grafo Híbrido (`app/agent.py`)

```mermaid
flowchart LR
    START((START)) --> GUARD["checar_guardrail\n(Determinístico, sem LLM)\nVerifica optout_em"]
    GUARD -->|"opt-out ativo"| END_OPT((END))
    GUARD -->|"liberado"| AGENT["agente_vendas\ntrim_messages(start_on='human')\nKV Cache: SYSTEM_PROMPT + contexto"]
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
        API-->>API: Guarda pool e grafo em app.state e expoe GET /healthz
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
            API-->>Client: 504 (Timeout) / 503 (DB/Pool) / 429 + Retry-After: 3 (Rate Limit)
        else Parceiro encontrado
            API->>Graph: grafo.ainvoke(..., config com thread_id, parceiro_id, optout_em e recursion_limit=8)
            Graph->>DB: aget_tuple(thread_id = parceiro-{id})
            alt optout_em preenchido
                Graph-->>API: Encerra em checar_guardrail sem chamar LLM
            else Liberado
                Graph->>LLM: agente_vendas envia [SYSTEM_PROMPT, contexto, *historico_trimado] (10s, 1 retry)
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

    Note over API, DB: Shutdown limpo: ao receber SIGTERM no PID 1, lifespan executa await pool.close()
```

---

## 🛡️ Segurança & Guardrails by Design

| Camada | Mecanismo Implementado | Proteção Garantida |
| :--- | :--- | :--- |
| **Autenticação na Borda (`app/api.py`)** | `Bearer` (`Depends(verificar_token)`) em `/chat` e HMAC `sha256` (`X-Hub-Signature-256`, *fail-closed* se segredo vazio) sobre `await request.body()` em `/webhook/whatsapp` com `hmac.compare_digest` | Bloqueia requisições não autorizadas com `401`, impede forjamento com segredo vazio e previne *timing attacks*. |
| **Anti-IDOR nas Tools (`app/tools.py`)** | `config: RunnableConfig` importado em runtime na assinatura de `registrar_proposta` | O `@tool` remove `config` do schema JSON enviado ao LLM (`produto_codigo` é o único argumento visível); o `parceiro_id` vem exclusivamente do servidor. |
| **Guardrail Determinístico (`app/agent.py`)** | Nó `checar_guardrail` + `rotear_guardrail` antes de `agente_vendas` | Bloqueia parceiros com `optout_em` em código (imune a *prompt injection* e sem custo de LLM). |
| **Idempotência & Auditoria (`app/db.py`)** | `validar_parceiro_para_proposta`, `montar_valores_produto` (snapshot `jsonb`) e `INSERT ... ON CONFLICT (chave_idempotencia) DO NOTHING RETURNING ...` | Elimina duplicidade sob cliques/retries paralelos e preserva os valores comerciais vigentes na data da proposta. |
| **RAG Híbrido & Fallback (`app/db.py`, `app/tools.py`)** | CTEs `lex` (`tsvector`/GIN) + `sem` (`pgvector`/HNSW com `<= max_dist`) + `FULL OUTER JOIN USING(id)` + RRF (`k=60`) + `except Exception: vetor = None` | Evita lixo no prompt quando nada passa no threshold e degrada automaticamente para busca lexical se a API de embeddings falhar. |
| **Memória & Prompt Caching (`app/agent.py`)** | `trim_messages(..., strategy="last", start_on="human", allow_partial=False)` + `SystemMessage` estático separado do contexto | Evita `ToolMessage` órfã (HTTP 400 na API do LLM) e preserva o prefixo fixo no topo para aproveitamento de KV Cache. |
| **Orçamento de Tempo & HTTP (`app/config.py`, `app/api.py`)** | `LLM_TIMEOUT_S=10`, `LLM_MAX_RETRIES=1`, `recursion_limit: 8` na raiz do `config` e tratamento explícito `429` (`Retry-After: 3`), `503` e `504` | Respeita o deadline mínimo de 10s do Gemini 2.5 mantendo o pior caso de uma chamada ao LLM abaixo de 30s do LB, trava loops e evita `200 OK` mascarando falhas. |
| **Pool & Container (`app/db.py`, `Dockerfile`)** | `prepare_threshold=None`, `check_connection`, `max_lifetime=300`, `USER appuser`, `CMD` em *exec form* (PID 1), `.env` no `.dockerignore` | Compatível com Supabase Transaction Pooler, recicla conexões ociosas, aplica menor privilégio e fecha o pool no `SIGTERM`. |

---

## 🧭 Decisões de Arquitetura & Trade-offs (Mini-ADRs)

| Decisão | Por que foi escolhida | Trade-off assumido | Gatilho para evoluir |
| :--- | :--- | :--- | :--- |
| **Monólito Modular em Docker/EC2 + Postgres** | 1 time, deploy rápido, fronteiras limpas por módulo (`config/db/llm/tools/agent/api`) e baixo custo operacional | Sem escala independente por módulo nem mensageria assíncrona ainda | Introduzir fila (SQS/Kafka) + workers (KEDA por profundidade da fila, não CPU) quando houver picos concorrentes ou webhook assíncrono em volume |
| **SQL exato para preços × RAG híbrido para objeções** | Preço e comissão têm tolerância zero a erro; objeções exigem captura de sinônimos e termos exatos | Exige manter dois caminhos de leitura distintos e re-indexar `embedding` ao trocar o modelo de embedding | Adicionar Reranker cross-encoder ou motor dedicado (OpenSearch) quando a base passar de dezenas de milhares de trechos ou p95 > 200 ms |
| **`LLM_TIMEOUT_S=10` e `LLM_MAX_RETRIES=1`** | O Gemini 2.5 Flash rejeita deadlines `< 10s` com HTTP 400; 1 tentativa + 1 retry mantém cada chamada ao LLM abaixo de 30s do LB | Menos retries automáticos em oscilações prolongadas; turnos com múltiplas chamadas de tool podem somar latência acima de 30s | Adotar streaming (SSE) para chat web ou processamento assíncrono via fila + worker em WhatsApp de alto volume |
| **`RunnableConfig` para `parceiro_id`** | Move autorização de "instrução no prompt" para contrato em código verificado no JSON Schema da tool | Exige resolver a identidade na borda (`api.py`) antes de invocar o grafo | Evoluir para defesa contra *indirect prompt injection* (separação plano de controle × plano de dados) quando o agente ler conteúdo externo não confiável |
| **`ON CONFLICT` + snapshot `valores jsonb`** | Garante idempotência atômica no Postgres e auditoria histórica imutável dos valores ofertados | Chave diária (`parceiro:produto:data`) limita a 1 proposta por produto/dia | Adotar `Idempotency-Key` ponta a ponta e padrão Saga ao integrar APIs externas de faturamento/CRM |

---

## 🔌 Endpoints & Estrutura do Projeto

| Método | Rota | Descrição | Retorno Esperado |
| :--- | :--- | :--- | :--- |
| `GET` | `/healthz` | Liveness check do processo HTTP | `{"ok": true}` |
| `POST` | `/chat` | Autentica `Bearer`, consulta parceiro, carrega memória e executa grafo híbrido (`429`/`503`/`504` tratados) | `{"resposta": "..."}` |
| `POST` | `/webhook/whatsapp` | Valida assinatura HMAC `X-Hub-Signature-256` (*fail-closed*) e encaminha evento para `atender()` (`401` se inválida) | `{"resposta": "..."}` |

```text
aws_deploy/
├── app/
│   ├── __init__.py          # Marca app como pacote Python
│   ├── config.py            # Variáveis de ambiente (.env / runtime), modelos, pool e timeouts
│   ├── db.py                # AsyncConnectionPool, SQL exato, RAG híbrido (RRF), regras puras e ON CONFLICT
│   ├── llm.py               # Contratos ModeloDeChat e Embedder (Protocol), adaptadores Gemini e Fakes
│   ├── tools.py             # Factory criar_tools(pool, embedder): catálogo, objeções (fallback) e proposta (Anti-IDOR)
│   ├── agent.py             # Grafo híbrido (checar_guardrail -> agente_vendas <-> ToolNode), trim_messages e KV Cache
│   └── api.py               # lifespan, auth Bearer/HMAC, /healthz, /chat, /webhook/whatsapp e tradução HTTP
├── sql/
│   ├── 000_schema_inicial.sql   # Tabelas base reproduzíveis (parceiros, produtos, propostas, playbook_objecoes, mensagens)
│   ├── 001_rag_hibrido.sql      # Extensão vector, tsv gerado (pesos A/B), GIN, HNSW e índice parcial de debounce
│   └── 002_seed_exemplo.sql     # Massa fictícia (FoodCo) idempotente para reprodução local
├── Dockerfile               # python:3.12-slim + uv + cache de camadas + appuser + Uvicorn PID 1
├── .dockerignore            # Bloqueia .env, .venv e artefatos locais do build
├── .env.example             # Contrato completo de variáveis de ambiente
├── migrate.py               # Criação avulsa das tabelas do AsyncPostgresSaver (fora do boot)
├── indexar_playbook.py      # Script avulso de indexação de embeddings (RETRIEVAL_DOCUMENT) no playbook
├── pyproject.toml           # Dependências explícitas de runtime
├── uv.lock                  # Lockfile determinístico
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

### 4. Testar os 3 fluxos principais
```bash
# Health check
curl http://localhost:8000/healthz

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

## 🗺️ Roadmap

- [x] **Estágio 1 — Fundação & Deploy Inicial:** Event Loop assíncrono, `lifespan`, `Protocol`/`FakeLLM`, Docker não-root (Uvicorn PID 1 + `SIGTERM`) e deploy na AWS EC2.
- [x] **Estágio 2 — Borda Segura & Resiliência:** autenticação `Bearer` e HMAC *fail-closed* com `hmac.compare_digest`, orçamento de timeout (`10s`, `1` retry), `recursion_limit: 8`, fallback para resposta vazia e semântica HTTP (`429`/`503`/`504`).
- [x] **Estágio 3 — Dados, RAG Híbrido & Segurança de Tools:** pool com `check_connection`/`max_lifetime=300`, separação por tipo de dado (SQL exato para catálogo × RAG híbrido GIN + HNSW + threshold + RRF + fallback lexical), Anti-IDOR via `RunnableConfig`, regras de elegibilidade puras e `ON CONFLICT` idempotente com snapshot `jsonb`.
- [x] **Orquestração & Memória (Estágio 5 — parcial):** grafo híbrido (`checar_guardrail` determinístico + `agente_vendas ⇄ ToolNode`), `trim_messages(start_on="human")` e ordem de mensagens para KV Cache.
- [ ] **Qualidade, Observabilidade & CI (Próxima entrega):** suíte `pytest` offline, endpoint `/readyz` (checagem real do Postgres), logs JSON estruturados (`thread_id`, latência e tokens), suíte de **Evals** com métricas medidas e pipeline GitHub Actions CI.
- [ ] **Estágio 4 — Mensageria Assíncrona & Escala:** webhook oficial do WhatsApp desacoplado (`mensagens_recebidas` + `ON CONFLICT`), debounce seguro (`WHERE id_mensagem = ANY(%s)`), lock distribuído (`TTL` + `owner_id` + Lua) e autoscaling por fila (KEDA).

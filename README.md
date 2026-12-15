# Sales Agent — Arquitetura Agêntica em Produção na AWS

![Python](https://img.shields.io/badge/Python-3.12%2B-3776AB?style=flat-square&logo=python&logoColor=white)
![FastAPI](https://img.shields.io/badge/FastAPI-Async-009688?style=flat-square&logo=fastapi&logoColor=white)
![LangGraph](https://img.shields.io/badge/LangGraph-Stateful_Agent-1C3C3C?style=flat-square)
![PostgreSQL](https://img.shields.io/badge/PostgreSQL-Supabase-4169E1?style=flat-square&logo=postgresql&logoColor=white)
![Gemini](https://img.shields.io/badge/LLM-Gemini_2.5_Flash-4285F4?style=flat-square&logo=google&logoColor=white)
![Docker](https://img.shields.io/badge/Docker-Non--Root-2496ED?style=flat-square&logo=docker&logoColor=white)
![AWS EC2](https://img.shields.io/badge/AWS-EC2_t3.micro-FF9900?style=flat-square&logo=amazonaws&logoColor=white)

## Visão Geral

API assíncrona de atendimento comercial agêntico construída com **FastAPI**, **LangGraph**, **PostgreSQL (Supabase)** e **Gemini 2.5 Flash**, empacotada em container **Docker** e executando na **AWS EC2**.

O projeto nasceu da evolução de um protótipo de notebook para um serviço web desacoplado, com memória persistente por parceiro em banco relacional, isolamento de dependências externas via contrato (`Protocol`) e ciclo de vida gerenciado no startup/shutdown.

---

## Arquitetura

```mermaid
flowchart TD
    Cliente["Cliente HTTP (curl / Webhook)"]
    SG["AWS Security Group (Portas 22 e 8000 restritas /32)"]
    EC2["AWS EC2 Ubuntu t3.micro (us-east-1)"]
    Container["Container Docker (appuser nao-root)"]
    API["FastAPI + Uvicorn (PID 1 / lifespan)"]
    Grafo["LangGraph (compilado 1x + RunnableConfig)"]
    DB["Supabase Postgres (public.parceiros + public.checkpoints)"]
    LLM["LLM Adapter (Gemini 2.5 Flash ou FakeLLM)"]

    Cliente --> SG --> EC2 --> Container --> API --> Grafo
    API --> DB
    Grafo --> DB
    Grafo --> LLM
```

---

## Decisões de Arquitetura

| Pilar | Decisão | Por quê |
|---|---|---|
| **Event Loop livre** | `async/await` ponta a ponta (`psycopg_pool`, `ainvoke`, `FastAPI`) | Uma chamada síncrona trava a thread inteira do Uvicorn e impede o atendimento simultâneo de outras conversas. |
| **Ciclo de vida & Shutdown** | `lifespan` + `CMD ["uvicorn", ...]` (exec form) | Abre o pool e compila o grafo **1 única vez** no boot; como PID 1, o Uvicorn recebe `SIGTERM` da AWS e executa `await pool.close()` no `finally`. |
| **Stateless & `RunnableConfig`** | `thread_id = parceiro-{id}` e `contexto_message` por chamada | Grafo único reutilizado entre clientes, sem `closure` nem estado na RAM — sobrevive a restarts do container sem perder histórico. |
| **Memória persistente** | `AsyncPostgresSaver` com migração isolada em `migrate.py` | Evita *race condition* e *schema drift* no startup das réplicas ao nunca chamar `setup()` em runtime. |
| **Inversão de Dependência (DIP)** | `Protocol ModeloDeChat` + `FakeLLM` (~50 ms offline) | Permite testar todo o fluxo (`LLM_PROVIDER=fake`) sem rede, sem latência externa e com custo zero de tokens. |
| **Segurança & Container** | SQL `%s`, `public.parceiros`, `USER appuser`, `.dockerignore`, `PYTHONUNBUFFERED=1` | Previne SQL injection, aplica menor privilégio no container, barra `.env` da imagem e garante logs imediatos no stdout. |

---

## Estrutura do Projeto

```text
aws_deploy/
├── app/
│   ├── __init__.py      # Marca app como pacote Python
│   ├── config.py        # Variáveis de ambiente (.env / runtime) e timeouts
│   ├── db.py            # AsyncConnectionPool e consulta parametrizada em public.parceiros
│   ├── llm.py           # Contrato ModeloDeChat, FakeLLM offline e adaptador Gemini
│   ├── agent.py         # Montagem de contexto e compilação única do grafo LangGraph
│   └── api.py           # FastAPI lifespan, GET /healthz e POST /chat
├── Dockerfile           # Imagem python:3.12-slim com uv, appuser e Uvicorn PID 1
├── .dockerignore        # Impede .env, .venv e artefatos locais na imagem
├── .env.example         # Contrato de variáveis de ambiente
├── migrate.py           # Script avulso para criar tabelas do checkpointer (1x)
├── pyproject.toml       # Dependências enxutas de runtime
└── README.md
```

---

## Como Rodar Localmente

### 1. Configurar variáveis de ambiente

Copie o modelo para `.env` (nunca versionado no Git):

```bash
cp .env.example .env
```

Pontos de atenção no `.env`:
- **Supabase Pooler:** além de `DB_USER`, `DB_PASSWORD`, `DB_HOST`, `DB_PORT` e `DB_NAME`, preencha `SUPABASE_ID` com o project ref (`SEU_PROJETO_REF`).
- **Modo offline sem custo:** mantenha `LLM_PROVIDER=fake` para testar todo o pipeline usando o `FakeLLM` (~50 ms). Troque para `gemini` quando quiser usar `GOOGLE_API_KEY`.

### 2. Criar as tabelas do checkpointer (1 única vez)

Caso o banco ainda não possua as tabelas do `AsyncPostgresSaver`:

```bash
uv run --with-requirements pyproject.toml python migrate.py
```

### 3. Executar direto com `uv`

```bash
uv sync
uv run uvicorn app.api:app --host 0.0.0.0 --port 8000
```

### 4. Executar via Docker (ambiente idêntico à nuvem)

```bash
docker build -t sales-agent-ifood .
docker run --rm --env-file .env -p 8000:8000 sales-agent-ifood
```

*(Caso a porta `8000` já esteja em uso no host local, mapeie outra porta externa mantendo a `8000` no container: `-p 8001:8000`.)*

---

## Endpoints da API

### `GET /healthz`
Verifica se o serviço está de pé para receber tráfego.

```bash
curl http://localhost:8000/healthz
```

```json
{"ok": true}
```

### `POST /chat`
Identifica o parceiro pelo telefone, carrega o contexto e executa um turno da conversa preservando o histórico no PostgreSQL.

```bash
curl -X POST http://localhost:8000/chat \
  -H "Content-Type: application/json" \
  -d '{"telefone": "5511900000001", "texto": "Oi, qual o status do meu cadastro?"}'
```

```json
{"resposta": "Olá! O cadastro da sua loja está completo e vocês já estão elegíveis para vender."}
```

---

## Deploy na AWS (EC2 + Docker)

Fluxo limpo mantendo o `.env` fora do Git e dentro apenas da instância:

1. **Security Group da EC2:** liberar entrada apenas para o seu IP (`/32`) nas portas `22` (SSH) e `8000` (API).
2. **Na instância EC2 (Ubuntu):**

```bash
sudo apt-get update && sudo apt-get install -y docker.io git
git clone <URL_DO_SEU_REPOSITORIO> aws_deploy
cd aws_deploy
# Crie o .env na EC2 (chmod 600 .env) com as variáveis de produção
```

3. **Build e subida em segundo plano:**

```bash
sudo docker build -t sales-agent-ifood .
sudo docker run -d --restart unless-stopped --name sales-agent --env-file .env -p 8000:8000 sales-agent-ifood
sudo docker logs -f sales-agent
```

4. **Atualizações futuras após `git push`:**

```bash
cd ~/aws_deploy && git pull
sudo docker build -t sales-agent-ifood .
sudo docker stop sales-agent && sudo docker rm sales-agent
sudo docker run -d --restart unless-stopped --name sales-agent --env-file .env -p 8000:8000 sales-agent-ifood
```

5. **Validação pela internet:**

```bash
curl http://<IP_PUBLICO_EC2>:8000/healthz
curl -X POST http://<IP_PUBLICO_EC2>:8000/chat \
  -H "Content-Type: application/json" \
  -d '{"telefone": "5511900000001", "texto": "Oi"}'
```

> **FinOps:** ao encerrar os testes do dia, interrompa (*Stop*) a instância no console da AWS para zerar a cobrança de computação; o `--restart unless-stopped` sobe o container automaticamente quando a máquina for iniciada novamente.

---

## Roadmap de Evolução (5 Estágios)

- [x] **Estágio 1 — Fundação & Deploy Inicial:** Event Loop livre, `lifespan`, grafo compilado 1x + `RunnableConfig`, `Protocol`/`FakeLLM`, Docker não-root e EC2 na AWS.
- [ ] **Estágio 2 — Escala Horizontal & Borda:** múltiplas réplicas stateless atrás de Load Balancer, orçamento de timeout abaixo do LB, semântica HTTP (`429`/`503`/`504`) e assinatura HMAC/JWT.
- [ ] **Estágio 3 — Dados, Pooler & Segurança:** dimensionamento de pool + Transaction Pooler, anti-IDOR determinístico nas tools, `ON CONFLICT` idempotente e SQL exato vs RAG.
- [ ] **Estágio 4 — Filas, Debounce & Concorrência:** webhook desacoplado, lock distribuído com TTL + `owner_id`, debounce seguro (`WHERE id = ANY(%s)`), `ProcessPoolExecutor` e KEDA.
- [ ] **Estágio 5 — AI Gateway & Governança:** `trim_messages` com `start_on="human"`, roteamento híbrido + HITL, FinOps 80/20 + Circuit Breaker, OpenTelemetry + LGPD e Evals no CI.

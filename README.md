# Sales Agent

[![CI](https://github.com/jsantos-aie/sales-agent-aws/actions/workflows/ci.yml/badge.svg)](https://github.com/jsantos-aie/sales-agent-aws/actions/workflows/ci.yml)

Agente de vendas que conversa com donos de restaurante: informa preços, responde objeções e registra propostas. Recebe mensagens no formato do webhook do WhatsApp.

Projeto de estudo, com empresa e dados fictícios. O foco é o que costuma quebrar fora do notebook: mensagem repetida, modelo lento, clientes ao mesmo tempo e um LLM que não pode errar preço.

**Stack:** Python, FastAPI, LangGraph, Gemini, PostgreSQL com pgvector, SQS e Docker.

## Como funciona

```mermaid
flowchart LR
    WA["WhatsApp"] --> API["Webhook<br/>confere a assinatura"]
    API --> FILA["Fila SQS<br/>em ordem por cliente"]
    FILA --> WK["Worker<br/>junta mensagens seguidas"]
    WK --> AG["Agente<br/>LangGraph + Gemini"]
    CHAT["POST /chat"] --> AG
    AG --> P["Preços<br/>SQL exato"]
    AG --> O["Objeções<br/>busca híbrida"]
    AG --> R["Proposta<br/>grava uma vez só"]
    P & O & R --> DB[("PostgreSQL")]
```

O cliente manda "oi", "tá caro" e "tem desconto?" em sequência. O worker espera 5 segundos, junta as três e o agente responde **uma vez**.

## O que os testes provam

São 29 testes, que rodam no CI com um PostgreSQL de verdade.

| Situação | O que o sistema faz | Teste |
| :--- | :--- | :--- |
| 20 pedidos iguais de proposta ao mesmo tempo | Grava 1 e reconhece 19 como repetidos | [`test_vinte_propostas_paralelas_gera_uma`](tests/test_db_integracao.py) |
| O modelo tenta escolher em nome de quem age | Não consegue: a ferramenta não tem esse campo, e o id vem do servidor | [`test_tool_registrar_proposta_nao_expoe_parceiro_id`](tests/test_api_offline.py) |
| O modelo demora demais | Corta o turno em 25 s e devolve 504 | [`test_timeout_total_do_turno_retorna_504`](tests/test_api_offline.py) |
| O cliente pediu para não ser contatado | Encerra sem chamar o modelo | [`test_optout_nao_chama_modelo`](tests/test_api_offline.py) |
| O atendimento de um cliente dá erro | Os outros seguem, e a mensagem dele volta para a fila | [`test_worker_erro_de_uma_pessoa_nao_afeta_a_outra`](tests/test_fila_worker.py) |

## Decisões principais

- **Preço vem de SQL, não de RAG.** Preço errado é inaceitável. A busca híbrida (texto + vetor) fica só para objeções, onde sinônimo importa.
- **O webhook não chama o modelo.** Ele guarda na fila e responde. Se o worker cair, a mensagem continua lá.
- **Apagar da fila é sempre o último passo.** Se algo falhar antes, a mensagem volta. Depois de 5 entregas, vai para uma fila de erros.
- **Quem impede proposta repetida é o banco,** com chave única e `ON CONFLICT`, e não um `if` no Python.

O custo de cada escolha e quando mudar de ideia estão em [Decisões e trade-offs](docs/DETALHES.md#decisões-de-arquitetura--trade-offs-mini-adrs).

## Como rodar

Você precisa de [uv](https://docs.astral.sh/uv/getting-started/installation/) e Docker. O modelo padrão é falso, então não gasta nada.

**1. Banco e fila locais**

```bash
docker run -d --name sales-db -e POSTGRES_PASSWORD=local -p 5432:5432 pgvector/pgvector:pg17
docker run -d --name sqs-local -p 9324:9324 softwaremill/elasticmq-native
cp -n .env.example .env
```

**2. No `.env`, preencha estas linhas**

```dotenv
DB_HOST=localhost
DB_PASSWORD=local
SUPABASE_ID=
CHAT_TOKEN=teste
WHATSAPP_APP_SECRET=teste
SQS_ENDPOINT_URL=http://localhost:9324
```

**3. Tabelas e dados de exemplo**

```bash
until docker exec sales-db pg_isready -h localhost; do sleep 1; done
cat sql/*.sql | docker exec -i sales-db psql -q -U postgres
uv run python migrate.py
```

**4. Servidor, worker e mensagens, um terminal para cada**

```bash
uv run uvicorn app.api:app --port 8000
uv run python -m app.worker
uv run python simular_mensagem.py "oi" "tá caro" "tem desconto?"
```

A resposta aparece no terminal do worker. Para conversar com o Gemini, troque `LLM_PROVIDER` e `EMBEDDER_PROVIDER` para `gemini`, preencha `GOOGLE_API_KEY` e rode `uv run python indexar_playbook.py`.

**Testes:** `uv run pytest`

## O que ainda falta

- **Medir a qualidade das respostas.** Os testes provam que o sistema não quebra, mas ainda não que o agente vende bem. É o próximo passo.
- **Não responder duas vezes** quando a Meta reenvia a mensagem depois de 5 minutos, que é o limite da memória do SQS FIFO.
- **Enviar a resposta pelo WhatsApp.** Hoje ela só aparece no log do worker.
- **Rodar no SQS da AWS.** A fila só foi testada localmente, com ElasticMQ.

## Mais detalhes

[docs/DETALHES.md](docs/DETALHES.md) tem os fluxos completos, segurança, estrutura do código, deploy na EC2 e a lista do que foi e não foi testado.

Licença [MIT](LICENSE).

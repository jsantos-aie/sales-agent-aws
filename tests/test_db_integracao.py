import asyncio
import os
import shutil
import socket
import subprocess
from datetime import datetime, timezone
from pathlib import Path

import httpx
import psycopg
import pytest
from psycopg_pool import AsyncConnectionPool

import app.api as api
from app.db import buscar_playbook_hibrido, criar_proposta

REPO_ROOT = Path(__file__).resolve().parent.parent


def _encontrar_pg_bin() -> Path | None:
    candidatos = [
        Path("/opt/homebrew/opt/postgresql@17/bin"),
        Path("/opt/homebrew/opt/postgresql@16/bin"),
    ]
    for pasta in sorted(Path("/usr/lib/postgresql").glob("*/bin"), reverse=True):
        candidatos.append(pasta)

    for pasta in candidatos:
        if (pasta / "initdb").exists() and (pasta / "pg_ctl").exists():
            return pasta

    initdb_path = shutil.which("initdb")
    pg_ctl_path = shutil.which("pg_ctl")
    if initdb_path and pg_ctl_path:
        pasta_initdb = Path(initdb_path).parent
        if (pasta_initdb / "postgres").exists() and Path(pg_ctl_path).parent == pasta_initdb:
            return pasta_initdb
    return None


def _porta_livre() -> int:
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as s:
        s.bind(("127.0.0.1", 0))
        return s.getsockname()[1]


SQL_COLUNA_TSV = """
ALTER TABLE public.playbook_objecoes
ADD COLUMN IF NOT EXISTS tsv tsvector
GENERATED ALWAYS AS (
    setweight(to_tsvector('portuguese', replace(coalesce(tipo, ''), '_', ' ')), 'A') ||
    setweight(to_tsvector('portuguese', coalesce(argumento, '')), 'B')
) STORED;
"""


@pytest.fixture(scope="session")
def postgres_descartavel_sessao(tmp_path_factory):
    test_url = os.getenv("TEST_DATABASE_URL")
    if test_url:
        with psycopg.connect(test_url, autocommit=True) as conn:
            conn.execute((REPO_ROOT / "sql/000_schema_inicial.sql").read_text())
            conn.execute(SQL_COLUNA_TSV)
            conn.execute((REPO_ROOT / "sql/002_seed_exemplo.sql").read_text())
        yield test_url
        return

    pg_bin = _encontrar_pg_bin()
    if pg_bin is None:
        pytest.skip("Postgres local indisponível")

    base_dir = tmp_path_factory.mktemp("pg_test")
    data_dir = base_dir / "data"
    data_dir.mkdir()
    log_file = base_dir / "pg.log"
    porta = _porta_livre()

    subprocess.run(
        [
            str(pg_bin / "initdb"),
            "-D",
            str(data_dir),
            "-U",
            "postgres",
            "--auth=trust",
            "--no-locale",
            "--encoding=UTF8",
        ],
        check=True,
        stdout=subprocess.DEVNULL,
        stderr=subprocess.DEVNULL,
    )
    subprocess.run(
        [
            str(pg_bin / "pg_ctl"),
            "-D",
            str(data_dir),
            "-l",
            str(log_file),
            "-o",
            f"-c unix_socket_directories='' -p {porta} -h 127.0.0.1",
            "start",
        ],
        check=True,
        stdout=subprocess.DEVNULL,
    )

    db_url = f"postgresql://postgres@127.0.0.1:{porta}/postgres"
    try:
        with psycopg.connect(db_url, autocommit=True) as conn:
            conn.execute((REPO_ROOT / "sql/000_schema_inicial.sql").read_text())
            conn.execute(SQL_COLUNA_TSV)
            conn.execute((REPO_ROOT / "sql/002_seed_exemplo.sql").read_text())
        yield db_url
    finally:
        subprocess.run(
            [str(pg_bin / "pg_ctl"), "-D", str(data_dir), "stop", "-m", "immediate"],
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
        )


@pytest.fixture
def postgres_descartavel(postgres_descartavel_sessao):
    db_url = postgres_descartavel_sessao
    with psycopg.connect(db_url, autocommit=True) as conn:
        conn.execute("TRUNCATE public.propostas;")
        parceiro_id = conn.execute(
            "SELECT id FROM public.parceiros WHERE telefone = '5511900000001'"
        ).fetchone()[0]
    return db_url, str(parceiro_id)


def test_virada_do_dia_brasilia_gera_uma_proposta(postgres_descartavel):
    db_url, parceiro_id = postgres_descartavel

    async def rodar():
        async with AsyncConnectionPool(
            db_url, min_size=1, max_size=2, kwargs={"autocommit": True}
        ) as pool:
            t_2059_brt = datetime(2026, 12, 19, 23, 59, tzinfo=timezone.utc)
            t_2101_brt = datetime(2026, 12, 20, 0, 1, tzinfo=timezone.utc)
            t_0001_brt = datetime(2026, 12, 20, 3, 1, tzinfo=timezone.utc)
            r1 = await criar_proposta(pool, parceiro_id, "destaque_busca", agora=t_2059_brt)
            r2 = await criar_proposta(pool, parceiro_id, "destaque_busca", agora=t_2101_brt)
            r3 = await criar_proposta(pool, parceiro_id, "destaque_busca", agora=t_0001_brt)
            return r1, r2, r3

    r1, r2, r3 = asyncio.run(rodar())

    assert r1["duplicada"] is False
    assert r2["duplicada"] is True
    assert r1["proposta"]["id"] == r2["proposta"]["id"]
    assert r1["proposta"]["link"] == r2["proposta"]["link"]
    assert parceiro_id not in r1["proposta"]["link"]
    assert r3["duplicada"] is False

    with psycopg.connect(db_url) as conn:
        total = conn.execute("SELECT count(*) FROM public.propostas").fetchone()[0]
    assert total == 2


def test_vinte_propostas_paralelas_gera_uma(postgres_descartavel):
    db_url, parceiro_id = postgres_descartavel

    async def rodar():
        async with AsyncConnectionPool(db_url, min_size=1, max_size=10, kwargs={"autocommit": True}) as pool:
            resultados = await asyncio.gather(*[criar_proposta(pool, parceiro_id, "destaque_busca") for _ in range(20)])
            return resultados

    resultados = asyncio.run(rodar())

    assert sum(1 for r in resultados if r["duplicada"] is False) == 1
    assert sum(1 for r in resultados if r["duplicada"] is True) == 19
    with psycopg.connect(db_url) as conn:
        total = conn.execute("SELECT count(*) FROM public.propostas").fetchone()[0]
    assert total == 1


def test_busca_lexical_fallback_acerta_maioria_das_frases(postgres_descartavel):
    db_url, _ = postgres_descartavel
    casos = [
        ("Tá muito caro, tenho medo de pagar por clique", "preco"),
        ("Qual é o preço fixo sem cobrança escondida?", "preco"),
        ("A 99Food me ofereceu taxa menor que a de vocês", "concorrente"),
        ("O concorrente cobra menos na entrega", "concorrente"),
        ("Não tenho tempo agora pra parar a cozinha e ativar", "sem_tempo"),
        ("Demora quantos minutos pra configurar isso?", "sem_tempo"),
        ("Consegue dar um desconto na mensalidade?", "desconto"),
        ("Quero negociar condições fora da tabela", "desconto"),
        ("Já tentei anunciar antes e não vi resultado", "ja_tentei"),
        ("Como eu acompanho o resultado semana a semana?", "ja_tentei"),
        ("Meu sócio não confia em aplicativo de entrega", "outro"),
        ("Vou pensar melhor e te respondo semana que vem", "outro"),
    ]

    async def rodar():
        async with AsyncConnectionPool(
            db_url, min_size=1, max_size=2, kwargs={"autocommit": True}
        ) as pool:
            resultados = []
            for frase, esperado in casos:
                rows = await buscar_playbook_hibrido(pool, frase, vetor=None)
                resultados.append((esperado, rows))
            stopwords = await buscar_playbook_hibrido(pool, "a o de", vetor=None)
            return resultados, stopwords

    resultados, stopwords = asyncio.run(rodar())

    assert len(stopwords) > 0
    assert stopwords[0]["tipo"] == "outro"

    acertos = 0
    for esperado, rows in resultados:
        assert len(rows) > 0
        if rows[0]["tipo"] == esperado:
            acertos += 1
    assert acertos >= 10


def test_readyz_retorna_200_com_postgres_no_ar(postgres_descartavel):
    db_url, _ = postgres_descartavel

    async def rodar():
        async with AsyncConnectionPool(
            db_url, min_size=1, max_size=2, kwargs={"autocommit": True}
        ) as pool:
            api.app.state.pool = pool
            transport = httpx.ASGITransport(app=api.app)
            async with httpx.AsyncClient(
                transport=transport, base_url="http://test"
            ) as client:
                return await client.get("/readyz")

    resp = asyncio.run(rodar())

    assert resp.status_code == 200
    assert resp.json() == {"ok": True}


def test_inserir_nova_objecao_sem_id_apos_seed(postgres_descartavel):
    db_url, _ = postgres_descartavel
    novo_id = None
    with psycopg.connect(db_url, autocommit=True) as conn:
        try:
            novo_id = conn.execute(
                "INSERT INTO public.playbook_objecoes (tipo, argumento) "
                "VALUES ('teste', 'arg teste') RETURNING id"
            ).fetchone()[0]
            assert novo_id > 6
        finally:
            if novo_id is not None:
                conn.execute(
                    "DELETE FROM public.playbook_objecoes WHERE id = %s",
                    (novo_id,),
                )
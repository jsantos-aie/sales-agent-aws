CREATE EXTENSION IF NOT EXISTS vector;

ALTER TABLE public.playbook_objecoes
ADD COLUMN IF NOT EXISTS tsv tsvector
GENERATED ALWAYS AS (
            setweight(to_tsvector('portuguese', replace(coalesce(tipo, ''), '_', ' ')), 'A') ||
            setweight(to_tsvector('portuguese', coalesce(argumento, '')), 'B')
        ) STORED,
ADD COLUMN IF NOT EXISTS embedding vector(768);

CREATE INDEX IF NOT EXISTS playbook_objecoes_tsv_idx 
ON public.playbook_objecoes 
USING GIN(tsv);

CREATE INDEX IF NOT EXISTS playbook_objecoes_embedding_idx
ON public.playbook_objecoes 
USING hnsw(embedding vector_cosine_ops)
WITH (m = 16, ef_construction = 64);

CREATE INDEX IF NOT EXISTS mensagens_recebidas_pendentes_idx
ON public.mensagens_recebidas (telefone, recebida_em)
WHERE processada_em IS NULL;

DROP TABLE IF EXISTS public.rag_demo_chunks;
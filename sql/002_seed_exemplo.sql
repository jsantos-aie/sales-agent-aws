-- Dados fictícios de exemplo (FoodCo) para reprodução local/testes.

INSERT INTO public.parceiros (
    nome, telefone, cnpj, cidade, categoria, num_lojas,
    cadastro_completo, pendencias_cadastro, elegivel, motivo_inelegibilidade, optout_em
) VALUES
    (
        'Cantina da Nonna',
        '5511900000001',
        '11111111000101',
        'São Paulo',
        'Italiana',
        1,
        true,
        '{}',
        true,
        NULL,
        NULL
    ),
    (
        'Sabor da Vila',
        '5511900000002',
        '22222222000102',
        'Campinas',
        'Brasileira',
        2,
        false,
        ARRAY['alvará sanitário'],
        false,
        'Cadastro pendente de regularização',
        NULL
    ),
    (
        'Bistrô Central',
        '5511900000003',
        '33333333000103',
        'Belo Horizonte',
        'Contemporânea',
        1,
        true,
        '{}',
        true,
        NULL,
        now()
    )
ON CONFLICT (telefone) DO NOTHING;

INSERT INTO public.produtos (
    codigo, nome, descricao, mensalidade,
    comissao_adicional_pct, taxa_adesao, desconto_primeiro_mes_pct, observacao, ativo
) VALUES
    (
        'cupom_turbo',
        'Cupom Turbo',
        'Campanha automatizada de cupons patrocinados para aumentar recorrência no app.',
        59.90,
        NULL,
        0.00,
        NULL,
        'Cancelamento sem fidelidade a qualquer momento.',
        true
    ),
    (
        'destaque_busca',
        'Destaque na Busca',
        'Posicionamento prioritário nas buscas por categoria e região.',
        149.90,
        NULL,
        0.00,
        50.00,
        'Desconto de 50% válido na primeira mensalidade para parceiros elegíveis.',
        true
    ),
    (
        'entrega_parceira',
        'Entrega Parceira',
        'Frota de entregadores sob demanda operada pela plataforma FoodCo.',
        0.00,
        6.50,
        99.00,
        NULL,
        'Comissão adicional aplicada apenas sobre pedidos entregues pela frota parceira.',
        true
    )
ON CONFLICT (codigo) DO NOTHING;

INSERT INTO public.playbook_objecoes (id, tipo, argumento, ordem, ativo) VALUES
    (1, 'preco', 'O valor é fixo e previsível: não existe cobrança por clique.', 0, true),
    (2, 'concorrente', 'Não comentamos condições de outras empresas nem repetimos números delas.', 0, true),
    (3, 'sem_tempo', 'A ativação leva poucos minutos e é feita aqui mesmo pela conversa.', 0, true),
    (4, 'desconto', 'As condições são as da tabela comercial vigente; não há negociação fora dela.', 0, true),
    (5, 'ja_tentei', 'O Portal do Parceiro mostra o resultado semana a semana: dá para acompanhar.', 0, true),
    (6, 'outro', 'Entenda a preocupação com uma pergunta aberta antes de argumentar.', 0, true)
ON CONFLICT (id) DO NOTHING;

SELECT setval(
    pg_get_serial_sequence('public.playbook_objecoes', 'id'),
    COALESCE((SELECT max(id) FROM public.playbook_objecoes), 1),
    true
);

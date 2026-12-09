"""Análise prévia do texto extraído: legibilidade, tipo, seções, período, valores, tabelas e tamanho do resumo."""

from app.analise_pdf import (
    analisar,
    linhas_de_tabela,
    palavras_do_resumo,
    periodos,
    secoes,
    texto_legivel,
    tipo_provavel,
    valores,
)


def test_texto_legivel():
    assert texto_legivel("Relatório trimestral da cooperativa, com receita de R$ 48,7 milhões.")
    assert texto_legivel("Receita 2024 2025\n12.345,67 23.456,78\nTotal 99.999,99")  # tabela de números
    assert texto_legivel("a) item um\nb) item dois\nc) item três")
    # Fonte sem correspondência com letras (como no PDF do STF testado em 07/12/2026)
    assert not texto_legivel("/g4/g29/g31/g12/g49/g12/g6/g50 /g51/g12/g52/g20/g12/g36 " * 40)
    assert not texto_legivel("(cid:12)(cid:34)(cid:56) " * 40)
    assert not texto_legivel("Tribunal " + "(cid:12)" * 40)
    assert not texto_legivel("12.345 67.890 / - 2024")  # nenhuma letra


def test_tipo_provavel():
    assert tipo_provavel("TRIBUNAL DE JUSTIÇA\nACÓRDÃO\nVistos, relatados e discutidos...") == "acórdão"
    assert tipo_provavel("SENTENÇA\nI - RELATÓRIO\n...\nJULGO PROCEDENTE o pedido.") == "sentença"
    # Sem o título "sentença", mas com a abertura e a decisão típicas
    sentenca = "Trata-se de AÇÃO DE INDENIZAÇÃO proposta por Ana...\n" + "x " * 3000 + "JULGO PROCEDENTES"
    assert tipo_provavel(sentenca) == "sentença"
    # Sentença que cita um acórdão na fundamentação continua sendo sentença
    assert tipo_provavel("SENTENÇA\n" + "y " * 2000 + "conforme o acórdão do STJ...\nJULGO IMPROCEDENTE") == "sentença"
    assert tipo_provavel("PRIMEIRO TERMO ADITIVO AO CONTRATO DE LOCAÇÃO") == "termo aditivo de contrato"
    assert tipo_provavel("CONTRATO DE LOCAÇÃO\nCLÁUSULA PRIMEIRA - DO OBJETO") == "contrato"
    assert tipo_provavel("ATA DA REUNIÃO ORDINÁRIA DO CONSELHO") == "ata de reunião"
    assert tipo_provavel("Relatório comercial do terceiro trimestre") == "relatório financeiro ou de vendas"


def test_secoes_na_ordem_sem_repeticao():
    texto = (
        "CLÁUSULA PRIMEIRA - DO OBJETO. A locação...\n"
        "Cláusula 2ª - Do Prazo\n"
        "I - RELATÓRIO\n"
        "Fundamentação:\n"
        "Ementa: Ação de indenização. (citação, não é seção)\n"
        "Cláusula contratual prevista no ajuste anterior não se aplica.\n"
        "voto\n"
        "DISPOSITIVO\n"
        "Cláusula Primeira - Do Objeto\n"  # cabeçalho repetido em outra página, com outra caixa
    )
    assert secoes(texto) == [
        "CLÁUSULA PRIMEIRA - DO OBJETO", "Cláusula 2ª - Do Prazo",
        "I - RELATÓRIO", "Fundamentação", "DISPOSITIVO",
    ]


def test_tamanho_do_resumo_cresce_com_o_documento():
    assert palavras_do_resumo(2_000) == (150, 300)
    assert palavras_do_resumo(15_000) == (300, 500)
    assert palavras_do_resumo(50_000) == (500, 800)
    assert palavras_do_resumo(200_000) == (800, 1200)


def test_descricao_da_analise():
    analise = analisar("SENTENÇA\nII - FUNDAMENTAÇÃO\n...\nJULGO PROCEDENTE", paginas=3)
    assert analise.descricao().splitlines() == [
        "Tipo provável: sentença",
        f"Páginas: 3; caracteres de texto: {analise.caracteres}",
        "Seções encontradas: SENTENÇA | II - FUNDAMENTAÇÃO",
    ]
    assert "valores concedidos separados dos valores pedidos" in analise.orientacao

    truncada = analisar("ACÓRDÃO\nI - RELATÓRIO", paginas=88, truncado=True)
    assert truncada.descricao().splitlines() == [
        "Tipo provável: acórdão",
        f"Páginas do arquivo: 88; caracteres enviados (só o início, texto cortado): {truncada.caracteres}",
        "Seções encontradas no trecho enviado: ACÓRDÃO | I - RELATÓRIO",
    ]


# --- Pré-análise ampliada (#36) ---


def test_tipos_de_documentos_nao_juridicos():
    relatorio_mensal = "LOJA CENTRO LTDA\nRELATÓRIO MENSAL\nJaneiro de 2026\nFaturamento: R$ 48 mil."
    assert tipo_provavel(relatorio_mensal) == "relatório financeiro ou de vendas"
    assert tipo_provavel("DEMONSTRAÇÕES FINANCEIRAS DE 2025") == "relatório financeiro ou de vendas"
    assert tipo_provavel("Relatório de atividades da equipe de TI") == "relatório técnico ou gerencial"
    assert tipo_provavel("LAUDO TÉCNICO DE VISTORIA") == "relatório técnico ou gerencial"
    edital = "PREFEITURA MUNICIPAL DE TERESINA\nEDITAL DE PREGÃO ELETRÔNICO Nº 12/2026\nregido pela Lei nº 14.133"
    assert tipo_provavel(edital) == "edital"
    assert tipo_provavel("Proposta comercial nº 45 - Empresa X para Cliente Y") == "proposta comercial"
    assert tipo_provavel("ORÇAMENTO 2026-031\nCliente: Ana") == "proposta comercial"
    artigo = "Título\nResumo: ...\nPalavras-chave: IA; resumos\n" + "texto " * 200 + "\nREFERÊNCIAS\n..."
    assert tipo_provavel(artigo) == "artigo acadêmico"


def test_tipos_novos_nao_capturam_documentos_que_so_citam_as_palavras():
    lei = "LEI Nº 14.133, DE 1º DE ABRIL DE 2021\nLei de Licitações; dispõe sobre o edital.\nArt. 1º Esta Lei..."
    assert tipo_provavel(lei) == "lei ou norma"
    contrato = "CONTRATO DE PRESTAÇÃO DE SERVIÇOS\nCLÁUSULA PRIMEIRA - conforme o edital e a proposta comercial"
    assert tipo_provavel(contrato) == "contrato"
    assert tipo_provavel("Plano de migração para a nuvem. " + "texto " * 40 + "ver o relatório anterior") is None
    # "artigo" exige o resumo em inglês ou as palavras-chave E as referências
    assert tipo_provavel("Palavras-chave: vendas\nTexto sem lista de fontes") is None


def test_secoes_genericas_em_documentos_nao_juridicos():
    texto = (
        "EMPRESA X LTDA\n"
        "\n"
        "Relatório do trimestre, preparado pela diretoria comercial.\n"
        "1. Introdução\n"
        "O trimestre fechou acima da meta.\n"
        "2.1 - Resultados por loja\n"
        "A loja centro liderou as vendas.\n"
        "RISCOS E PENDÊNCIAS\n"
        "A inadimplência subiu.\n"
        "1 Produto A 10 20 30\n"  # linha de tabela, não título
        "Ver 1. Introdução para os detalhes.\n"
    )
    assert secoes(texto) == ["EMPRESA X LTDA", "1. Introdução", "2.1 - Resultados por loja", "RISCOS E PENDÊNCIAS"]


def test_secoes_genericas_ignoram_listas_sumarios_e_timbres():
    texto = (
        "PREFEITURA MUNICIPAL DE TERESINA\n"
        "SECRETARIA DE FINANÇAS\n"
        "Texto de abertura do documento, em frase comum.\n"
        "1. Objeto\n"
        "2. Prazos\n"
        "3. Valores\n"
        "Fim da lista e parágrafo normal.\n"
        "CONCLUSÕES GERAIS\n"
        "Fechamos o período no azul.\n"
    )
    assert secoes(texto) == ["CONCLUSÕES GERAIS"]


def test_secoes_juridicas_nao_misturam_titulos_genericos():
    texto = "SENTENÇA\nPROCESSO 123\nAna da Silva\nII - FUNDAMENTAÇÃO\nJOSÉ DOS SANTOS\nIII - DISPOSITIVO\n"
    assert secoes(texto) == ["SENTENÇA", "II - FUNDAMENTAÇÃO", "III - DISPOSITIVO"]


def test_periodos_do_inicio_do_documento():
    texto = (
        "Relatório de vendas - janeiro/2026\n"
        "Comparativo com o 4º trimestre de 2025 e com o exercício de 2024.\n"
        "Emitido em 05/02/2026; reunião em 15 de março de 2026; meta de jan/2026.\n"
        "Janeiro/2026 repetido.\n"
    )
    assert periodos(texto) == ["janeiro/2026", "4º trimestre de 2025", "exercício de 2024", "05/02/2026"]
    assert periodos("x " * 3000 + "março de 2026") == []  # só o início do documento conta
    assert periodos("Processo 1234567-89.2026.8.18.0001, nota 12/2026") == []


def test_valores_e_percentuais_na_ordem_sem_repeticao():
    texto = (
        "Faturamento de R$ 48.700,00 (alta de 12,5%), lucro de R$ 1,2 milhão e margem de -3 %. "
        "Repetindo: R$ 48.700,00. Em dólar, US$ 300 mil. Versão 2.5 não é a 1ª. Artigo 5º, inciso 10."
    )
    lista, total = valores(texto)
    assert lista == ["R$ 48.700,00", "12,5%", "R$ 1,2 milhão", "-3 %", "US$ 300 mil"]
    assert total == 5
    muitos = " ".join(f"R$ {i},00" for i in range(1, 31))
    lista, total = valores(muitos)
    assert len(lista) == 12 and total == 30 and lista[0] == "R$ 1,00"


def test_linhas_de_tabela():
    tabela = "Mês Receita Custo Margem\nJaneiro 10.000 7.000 30%\nFevereiro 12.000 8.000 33%\nMarço 9.500 7.100 25,3%\n"
    assert linhas_de_tabela(tabela) == 3
    # Frase com alguns números não é tabela
    assert linhas_de_tabela("Em 2026 vendemos 300 unidades em 12 lojas, segundo o relatório da diretoria comercial.") == 0


def test_descricao_com_periodo_valores_e_tabela():
    texto = (
        "RELATÓRIO MENSAL\nJaneiro de 2026\nFaturamento por loja\n"
        + "".join(f"Loja {i} {i}.000 {i}00 {i}%\n" for i in range(1, 5))
        + " e ".join(f"R$ {i},00" for i in range(1, 15))
    )
    linhas = analisar(texto, paginas=2).descricao().splitlines()
    assert linhas[0] == "Tipo provável: relatório financeiro ou de vendas"
    assert "Período ou datas no início do documento: Janeiro de 2026" in linhas
    assert any(
        linha.startswith("Valores e percentuais no texto (12 de 18, na ordem em que aparecem): 1%; 2%")
        for linha in linhas
    )
    assert "Linhas com aparência de tabela: 4" in linhas
    # Sem dados extras, nenhuma linha nova
    assert len(analisar("Texto corrido.", paginas=1).descricao().splitlines()) == 2


def test_secoes_de_trecho_seguem_o_criterio_do_documento_inteiro():
    trecho = "Depoimento.\nJOSE DOS SANTOS\nAfirmou que viu.\nII - FUNDAMENTAÇÃO\nO pedido procede."
    assert secoes(trecho) == ["JOSE DOS SANTOS", "II - FUNDAMENTAÇÃO"]  # sozinho, parece relatório
    assert secoes(trecho, genericos=False) == ["II - FUNDAMENTAÇÃO"]
    assert analisar("SENTENÇA\nI - RELATÓRIO\nII - FUNDAMENTAÇÃO", paginas=1).titulos_genericos is False
    assert analisar("RELATÓRIO MENSAL\n1. Vendas", paginas=1).titulos_genericos is True

"""Análise prévia do texto extraído: legibilidade, tipo, seções e tamanho do resumo."""

from app.analise_pdf import analisar, palavras_do_resumo, secoes, texto_legivel, tipo_provavel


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
    assert tipo_provavel("Relatório comercial do terceiro trimestre") is None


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

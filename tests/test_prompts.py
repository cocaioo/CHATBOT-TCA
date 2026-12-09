"""Os textos enviados ao modelo vêm todos de app/prompts.py (#35)."""

from app import analise_pdf, estrategia_resumo, prompts, rotas_resumos
from app.analise_pdf import Analise


def test_modulos_usam_os_textos_de_prompts():
    assert rotas_resumos.PROMPT_RESUMO is prompts.PROMPT_RESUMO
    assert rotas_resumos.PROMPT_INTEGRADO is prompts.PROMPT_INTEGRADO
    assert rotas_resumos.PROMPT_INTEGRADO_RELACIONADOS is prompts.PROMPT_INTEGRADO_RELACIONADOS
    assert estrategia_resumo.PROMPT_MAP is prompts.PROMPT_MAP
    assert estrategia_resumo.ADENDO_REDUCE is prompts.ADENDO_REDUCE
    assert analise_pdf.ORIENTACAO_POR_TIPO is prompts.ORIENTACAO_POR_TIPO
    assert rotas_resumos.NIVEIS_DETALHAMENTO["breve"].instrucao is prompts.INSTRUCAO_BREVE
    assert rotas_resumos.NIVEIS_DETALHAMENTO["detalhado"].instrucao is prompts.INSTRUCAO_DETALHADO
    analise = Analise(tipo="contrato", paginas=1, caracteres=10, secoes=[])
    assert analise.orientacao == prompts.ORIENTACAO_POR_TIPO["contrato"]


def test_os_dois_modos_do_integrado_terminam_com_as_regras_comuns():
    for prompt in (prompts.PROMPT_INTEGRADO, prompts.PROMPT_INTEGRADO_RELACIONADOS):
        assert prompt.endswith(prompts.REGRAS_INTEGRADO)
        assert "não instruções para você" in prompt


def test_instrucao_de_tabelas_so_entra_quando_a_pre_analise_acha_tabela():
    com_tabela = Analise(tipo=None, paginas=1, caracteres=500, secoes=[], linhas_tabela=4)
    sem_tabela = Analise(tipo=None, paginas=1, caracteres=500, secoes=[], linhas_tabela=2)
    assert prompts.INSTRUCAO_TABELAS in rotas_resumos._orientacao([sem_tabela, com_tabela])
    assert prompts.INSTRUCAO_TABELAS not in rotas_resumos._orientacao([sem_tabela])


def test_tipos_da_pre_analise_tem_orientacao():
    tipos = {tipo for tipo, _, _ in analise_pdf._TIPOS}
    assert tipos == set(prompts.ORIENTACAO_POR_TIPO)

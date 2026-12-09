"""Cliente do Gemini: testado sem chamar a API (sem chave nem internet)."""

import pytest

from app.config import config
from app.llm import LLMFalso, LLMGemini, criar_llm, opcoes_http, para_gemini


def test_conversao_separa_sistema_e_traduz_papeis():
    sistema, conteudos = para_gemini(
        [
            {"role": "system", "content": "Seja breve."},
            {"role": "system", "content": "Resumo: o usuário se chama Ana."},
            {"role": "user", "content": "Oi"},
            {"role": "assistant", "content": "Olá!"},
            {"role": "user", "content": "Qual é meu nome?"},
        ]
    )
    assert sistema == "Seja breve.\n\nResumo: o usuário se chama Ana."
    assert [c.role for c in conteudos] == ["user", "model", "user"]
    assert [c.parts[0].text for c in conteudos] == ["Oi", "Olá!", "Qual é meu nome?"]


def test_conversao_sem_sistema():
    sistema, conteudos = para_gemini([{"role": "user", "content": "Oi"}])
    assert sistema is None
    assert len(conteudos) == 1


def test_gemini_sem_chave_falha_com_mensagem_clara(monkeypatch):
    monkeypatch.setattr(config, "gemini_api_key", "")
    with pytest.raises(RuntimeError, match="GEMINI_API_KEY"):
        LLMGemini()


def test_configuracao_desliga_raciocinio(monkeypatch):
    monkeypatch.setattr(config, "gemini_api_key", "chave-de-teste")
    cliente = LLMGemini()  # só constrói o cliente; nenhuma requisição é feita
    cfg = cliente._configuracao("Seja breve.")
    assert cfg.system_instruction == "Seja breve."
    assert cfg.thinking_config.thinking_budget == 0
    assert cfg.max_output_tokens is None

    cfg_limitada = cliente._configuracao("Seja breve.", max_output_tokens=1024)
    assert cfg_limitada.max_output_tokens == 1024


def test_repete_so_falhas_temporarias_do_gemini(monkeypatch):
    monkeypatch.setattr(config, "llm_tentativas", 4)  # independe do LLM_TENTATIVAS do .env
    repeticao = opcoes_http().retry_options
    assert repeticao.attempts == 4
    assert 503 in repeticao.http_status_codes and 429 not in repeticao.http_status_codes


def test_criar_llm(monkeypatch):
    monkeypatch.setattr(config, "llm_provedor", "falso")
    assert isinstance(criar_llm(), LLMFalso)
    monkeypatch.setattr(config, "llm_provedor", "openai")
    with pytest.raises(ValueError, match="gemini"):
        criar_llm()


async def test_llm_falso_registra_modelo_escolhido():
    llm = LLMFalso(atraso=0)
    await llm.gerar([{"role": "user", "content": "Oi"}])
    assert llm.ultimo_modelo == config.llm_modelo
    await llm.gerar([{"role": "user", "content": "Oi"}], modelo="gemini-3.8-flash")
    assert llm.ultimo_modelo == "gemini-3.8-flash"

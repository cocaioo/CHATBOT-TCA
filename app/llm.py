"""Acesso ao modelo de linguagem (seção 9, decisão 8).

O modelo é o Gemini 3.1 Flash-Lite, acessado pelo SDK oficial do Google (`google-genai`).
O modelo simulado permite rodar os testes automatizados sem chave nem internet.

O restante da aplicação trabalha com mensagens no formato
`{"role": "system" | "user" | "assistant", "content": "..."}`;
a conversão para o formato do Gemini fica isolada neste módulo.
"""

import asyncio
from typing import Protocol

from .config import config

Mensagens = list[dict[str, str]]


class ClienteLLM(Protocol):
    async def gerar(
        self,
        mensagens: Mensagens,
        *,
        max_output_tokens: int | None = None,
        modelo: str | None = None,
    ) -> str: ...


class LLMFalso:
    """Modelo simulado: repete o pedido. Usado nos testes."""

    def __init__(self, atraso: float = 0.05) -> None:
        self.atraso = atraso
        self.ultimo_modelo: str | None = None

    async def gerar(
        self,
        mensagens: Mensagens,
        *,
        max_output_tokens: int | None = None,
        modelo: str | None = None,
    ) -> str:
        self.ultimo_modelo = modelo or config.llm_modelo
        pedido = next((m["content"] for m in reversed(mensagens) if m["role"] == "user"), "")
        await asyncio.sleep(self.atraso)
        return f"[modelo simulado] Você perguntou: {pedido}"


# Papéis da aplicação -> papéis do Gemini
PAPEL_GEMINI = {"user": "user", "assistant": "model"}


def para_gemini(mensagens: Mensagens):
    """Separa a instrução de sistema e converte as demais mensagens para `types.Content`.

    O Gemini recebe a instrução de sistema à parte (`system_instruction`) e chama
    o papel do assistente de "model".
    """
    from google.genai import types

    sistema = "\n\n".join(m["content"] for m in mensagens if m["role"] == "system") or None
    conteudos = [
        types.Content(role=PAPEL_GEMINI[m["role"]], parts=[types.Part.from_text(text=m["content"])])
        for m in mensagens
        if m["role"] != "system"
    ]
    return sistema, conteudos


# Falhas temporárias que valem nova tentativa: 503 ("alta demanda", comum no Gemini), 500,
# 502, 504 e 408. O 429 (cota de requisições esgotada) fica de fora: a cota por minuto ou
# por dia não se renova nos poucos segundos da espera, e insistir só atrasa o erro.
CODIGOS_REPETIDOS = (408, 500, 502, 503, 504)


def opcoes_http():
    from google.genai import types

    return types.HttpOptions(
        # A instrução de sistema (system_instruction) só é aceita na versão v1beta da
        # API; na v1, padrão desta versão do SDK, a chamada é recusada com erro 400.
        api_version="v1beta",
        timeout=int(config.llm_timeout_segundos * 1000),
        # Repete após 1 a 2 s e depois 2 a 3 s. A rota limita o tempo total (LLM_TIMEOUT_SEGUNDOS).
        retry_options=types.HttpRetryOptions(
            attempts=config.llm_tentativas, initial_delay=1.0, max_delay=4.0,
            http_status_codes=list(CODIGOS_REPETIDOS),
        ),
    )


class LLMGemini:
    """Cliente do Gemini pelo SDK oficial `google-genai`."""

    def __init__(self) -> None:
        if not config.gemini_api_key:
            raise RuntimeError(
                "GEMINI_API_KEY não configurada. Gere uma chave no Google AI Studio e "
                "coloque-a no arquivo .env (veja o README)."
            )
        from google import genai

        self.cliente = genai.Client(api_key=config.gemini_api_key, http_options=opcoes_http())

    def _configuracao(self, sistema: str | None, max_output_tokens: int | None = None):
        from google.genai import types

        return types.GenerateContentConfig(
            system_instruction=sistema,
            max_output_tokens=max_output_tokens,
            # 0 desliga o "raciocínio" do Gemini: a resposta chega mais cedo.
            thinking_config=types.ThinkingConfig(thinking_budget=config.llm_orcamento_raciocinio),
        )

    async def gerar(
        self,
        mensagens: Mensagens,
        *,
        max_output_tokens: int | None = None,
        modelo: str | None = None,
    ) -> str:
        sistema, conteudos = para_gemini(mensagens)
        resposta = await self.cliente.aio.models.generate_content(
            model=modelo or config.llm_modelo,
            contents=conteudos,
            config=self._configuracao(sistema, max_output_tokens=max_output_tokens),
        )
        return resposta.text or ""


def criar_llm() -> ClienteLLM:
    if config.llm_provedor == "gemini":
        return LLMGemini()
    if config.llm_provedor == "falso":
        return LLMFalso()
    raise ValueError(f"LLM_PROVEDOR desconhecido: {config.llm_provedor!r} (use 'gemini' ou 'falso')")

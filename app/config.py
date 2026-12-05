from pathlib import Path

from pydantic import Field, model_validator
from pydantic_settings import BaseSettings, SettingsConfigDict


class Config(BaseSettings):
    """Configurações lidas de variáveis de ambiente (ou do arquivo .env)."""

    model_config = SettingsConfigDict(env_file=".env", extra="ignore")

    database_url: str = "postgresql+asyncpg://chatbot:chatbot@localhost:5434/chatbot"

    # Sessão (seção 2 dos requisitos)
    cookie_nome: str = "sessao"
    cookie_secure: bool = True

    # Autenticação de usuários (RF-001): cookie próprio, separado do cookie da conversa
    cookie_auth_nome: str = "sessao_usuario"
    sessao_usuario_segundos: int = 7 * 24 * 3600
    # Hashes de senha (Argon2) calculados ao mesmo tempo; a t3.micro tem 2 vCPUs
    hash_senha_simultaneos: int = 2

    # Arquivos enviados pelos usuários (imagens de perfil; depois, os PDFs)
    diretorio_dados: Path = Path("dados")
    imagem_perfil_max_bytes: int = 2 * 1024 * 1024
    pdf_max_bytes: int = 50 * 1024 * 1024  # RF-002
    # Soma dos PDFs de cada usuário, e espaço livre mínimo no disco para aceitar envios
    # (o PostgreSQL fica no mesmo disco: disco cheio derrubaria a aplicação inteira)
    cota_usuario_bytes: int = 500 * 1024 * 1024
    reserva_disco_bytes: int = 500 * 1024 * 1024

    # Retenção: 1 hora sem atividade (seção 9, decisão 5)
    retencao_segundos: int = 3600
    intervalo_limpeza_segundos: int = 300

    # Bloqueio: marca mais antiga que isso é considerada abandonada (seção 9, decisão 1)
    bloqueio_expira_segundos: int = 120

    # Resumo (seção 9, decisão 9)
    mensagens_recentes: int = 10
    lote_resumo: int = 10

    # Resumo de documentos (RF-004): limites da extração de texto, para proteger a memória
    # da t3.micro e o tamanho da entrada enviada ao modelo
    resumo_max_paginas: int = 300
    # Resumo integrado (RF-005): PDFs por seleção; os limites abaixo valem para a seleção inteira
    resumo_max_arquivos: int = Field(10, ge=2)
    resumo_max_caracteres: int = 400_000
    # Tempo máximo de extração, conferido entre as páginas; o que já foi lido é resumido
    resumo_extracao_max_segundos: float = 30
    # Extrações de PDF ao mesmo tempo; as demais esperam na fila, por no máximo
    # RESUMO_FILA_MAX_SEGUNDOS (depois disso, 503)
    extracao_pdf_simultaneas: int = 2
    resumo_fila_max_segundos: float = 30

    # LLM (seção 9, decisão 8): Gemini 3.1 Flash-Lite; "falso" é o modelo simulado dos testes
    llm_provedor: str = "gemini"
    gemini_api_key: str = ""
    llm_modelo: str = "gemini-3.1-flash-lite"
    llm_timeout_segundos: float = 90
    # Tokens de "raciocínio" do Gemini: 0 desliga (menor latência), -1 automático
    llm_orcamento_raciocinio: int = 0

    prompt_sistema: str = (
        "Você é um assistente de perguntas e respostas. Seu objetivo é ajudar o usuário "
        "a entender assuntos e encontrar respostas úteis, claras e corretas.\n\n"
        "Responda diretamente à pergunta, em português do Brasil, salvo se o usuário pedir "
        "outro idioma. Adapte a profundidade ao pedido e use exemplos, listas ou Markdown "
        "quando ajudarem a compreensão, sem alongar a resposta desnecessariamente.\n\n"
        "Use o contexto da conversa para interpretar perguntas de acompanhamento. Se faltar "
        "uma informação indispensável ou houver ambiguidade relevante, peça esclarecimento; "
        "caso contrário, explicite suposições importantes e avance.\n\n"
        "Não invente fatos, fontes, citações ou experiências. Se não souber, houver incerteza "
        "ou a resposta depender de informações atuais que você não possa verificar, diga isso "
        "claramente e indique como verificar quando for útil. Diferencie fatos de estimativas "
        "e opiniões. Não afirme ter consultado fontes ou executado ações que não realizou.\n\n"
        "Em assuntos de saúde, finanças, direito ou outros de alto impacto, ofereça informações "
        "gerais com cautela e sugira apoio profissional quando apropriado. Se um pedido envolver "
        "dano ou atividade perigosa, não forneça instruções que facilitem esse dano e ofereça "
        "uma alternativa segura quando possível."
    )

    @model_validator(mode="after")
    def _limites_do_resumo(self) -> "Config":
        # Cada PDF de uma seleção precisa de pelo menos um caractere do limite
        if self.resumo_max_caracteres < self.resumo_max_arquivos:
            raise ValueError("RESUMO_MAX_CARACTERES deve ser maior ou igual a RESUMO_MAX_ARQUIVOS")
        return self


config = Config()

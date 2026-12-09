from pathlib import Path

from pydantic import Field, model_validator
from pydantic_settings import BaseSettings, SettingsConfigDict


class Config(BaseSettings):
    """Configurações lidas de variáveis de ambiente (ou do arquivo .env)."""

    model_config = SettingsConfigDict(env_file=".env", extra="ignore")

    database_url: str = "postgresql+asyncpg://chatbot:chatbot@localhost:5434/chatbot"

    # Autenticação de usuários (RF-001). Cookie só por HTTPS: deixe true em produção
    cookie_secure: bool = True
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

    # Intervalo da rotina de limpeza (sessões expiradas e exclusões pendentes de PDFs)
    intervalo_limpeza_segundos: int = 300

    # Resumo de documentos (RF-004): limites da extração de texto, para proteger a memória
    # da t3.micro e o tamanho da entrada enviada ao modelo
    resumo_max_paginas: int = 300
    # Resumo integrado (RF-005): PDFs por seleção; os limites abaixo valem para a seleção inteira
    resumo_max_arquivos: int = Field(10, ge=2)
    # Medido com o Gemini 3.1 Flash-Lite: até 200 mil, de 5 a 12 s na maioria das vezes (casos
    # isolados de 15,7 e 19,5 s); com 400 mil, de 24 a 47 s, acima da meta de menos de 30 s por
    # resumo (seção 7 do enunciado). Detalhes no README, seção 7, "Tempo de resposta".
    resumo_max_caracteres: int = 200_000
    # Teto de extração para documentos longos via Map-Reduce paralelo; acima disso (ou se
    # RESUMO_MAP_REDUCE_ATIVO=false), a aplicação usa a janela estrutural (início + seções + fim)
    # dentro de `resumo_max_caracteres`.
    resumo_max_caracteres_extracao: int = 600_000
    resumo_bloco_caracteres: int = Field(150_000, ge=1)
    resumo_max_blocos: int = Field(4, ge=1)
    # Teto de tokens de saída por bloco na fase Map (evita transcrever tabelas inteiras por 40+ s)
    resumo_map_max_tokens: int = Field(1024, ge=128)
    # Timeout por tentativa de bloco na fase Map: evita que 1 chamada travada queime os 90 s inteiros
    resumo_map_timeout_segundos: float = Field(25.0, gt=0)
    resumo_map_reduce_ativo: bool = True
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
    # Modelos Gemini liberados para escolha do usuário na geração de resumos (separados por vírgula)
    llm_modelos_disponiveis: str = "gemini-3.1-flash-lite,gemini-3.5-flash,gemini-3.8-flash"
    # Meta de desempenho do projeto (seção 7 do enunciado): resumo gerado em menos de 30 s
    resumo_meta_segundos: float = Field(30.0, gt=0)
    llm_timeout_segundos: float = 90
    # Tentativas por resumo quando o Gemini falha temporariamente (408, 500, 502, 503, 504); 1 desliga
    llm_tentativas: int = Field(3, ge=1)
    # Limite global de chamadas simultâneas ao Gemini (evita rajadas 429 no Map-Reduce paralelo)
    llm_chamadas_simultaneas: int = Field(4, ge=1)
    # Tokens de "raciocínio" do Gemini: 0 desliga (menor latência), -1 automático
    llm_orcamento_raciocinio: int = 0

    @property
    def modelos_disponiveis(self) -> list[str]:
        """Lista ordenada e sem duplicatas dos modelos Gemini permitidos (sempre inclui o padrão)."""
        itens = [m.strip() for m in self.llm_modelos_disponiveis.split(",") if m.strip()]
        if self.llm_modelo and self.llm_modelo not in itens:
            itens.insert(0, self.llm_modelo)
        return list(dict.fromkeys(itens))

    @model_validator(mode="after")
    def _limites_do_resumo(self) -> "Config":
        # Cada PDF de uma seleção precisa de pelo menos um caractere do limite
        if self.resumo_max_caracteres < self.resumo_max_arquivos:
            raise ValueError("RESUMO_MAX_CARACTERES deve ser maior ou igual a RESUMO_MAX_ARQUIVOS")
        if self.resumo_max_caracteres_extracao < self.resumo_max_caracteres:
            raise ValueError("RESUMO_MAX_CARACTERES_EXTRACAO deve ser maior ou igual a RESUMO_MAX_CARACTERES")
        return self


config = Config()

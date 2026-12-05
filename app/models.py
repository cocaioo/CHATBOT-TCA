import uuid
from datetime import datetime

from sqlalchemy import BigInteger, Boolean, DateTime, ForeignKey, SmallInteger, String, Text, func
from sqlalchemy.dialects.postgresql import UUID
from sqlalchemy.orm import DeclarativeBase, Mapped, mapped_column, relationship


class Base(DeclarativeBase):
    pass


class Conversa(Base):
    __tablename__ = "conversas"

    # uuid4 usa gerador criptográfico (os.urandom): ID imprevisível (seção 2, decisão 5)
    id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), primary_key=True, default=uuid.uuid4)
    criada_em: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())
    ultima_atividade: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now(), index=True
    )
    # Preenchido enquanto uma resposta está sendo gerada (bloqueio)
    em_geracao_desde: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    geracao_id: Mapped[uuid.UUID | None] = mapped_column(UUID(as_uuid=True))
    resumo: Mapped[str | None] = mapped_column(Text)
    # ID da última mensagem coberta pelo resumo (0 = nenhuma)
    resumo_ate_id: Mapped[int] = mapped_column(BigInteger, default=0, server_default="0")


class Mensagem(Base):
    __tablename__ = "mensagens"

    id: Mapped[int] = mapped_column(BigInteger, primary_key=True, autoincrement=True)
    conversa_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("conversas.id", ondelete="CASCADE"), index=True
    )
    papel: Mapped[str] = mapped_column(String(16))  # "usuario" ou "assistente"
    conteudo: Mapped[str] = mapped_column(Text)
    criada_em: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())


class Usuario(Base):
    __tablename__ = "usuarios"

    id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), primary_key=True, default=uuid.uuid4)
    nome_completo: Mapped[str] = mapped_column(String(120))
    # Username e email são guardados em minúsculas: a unicidade não diferencia maiúsculas
    username: Mapped[str] = mapped_column(String(30), unique=True)
    email: Mapped[str] = mapped_column(String(254), unique=True)
    # Hash Argon2 (inclui sal e parâmetros); a senha em si nunca é armazenada
    senha_hash: Mapped[str] = mapped_column(String(255))
    descricao: Mapped[str | None] = mapped_column(Text)
    # Nome do arquivo dentro de <diretorio_dados>/imagens_perfil
    imagem_perfil: Mapped[str | None] = mapped_column(String(64))
    criado_em: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())


class SessaoUsuario(Base):
    __tablename__ = "sessoes_usuario"

    # SHA-256 do token do cookie: um vazamento do banco não entrega sessões válidas
    token_hash: Mapped[str] = mapped_column(String(64), primary_key=True)
    usuario_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("usuarios.id", ondelete="CASCADE"), index=True
    )
    criada_em: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())
    expira_em: Mapped[datetime] = mapped_column(DateTime(timezone=True), index=True)


class Arquivo(Base):
    """Metadados de um PDF enviado (RF-002). O conteúdo fica em <diretorio_dados>/pdfs/<id>.pdf."""

    __tablename__ = "arquivos"

    id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), primary_key=True, default=uuid.uuid4)
    usuario_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("usuarios.id", ondelete="CASCADE"), index=True
    )
    # Nome enviado pelo cliente, só para exibição; nunca é usado como caminho no disco
    nome: Mapped[str] = mapped_column(String(255))
    tamanho_bytes: Mapped[int] = mapped_column(BigInteger)
    enviado_em: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())


class Resumo(Base):
    """Resumo gerado pelo modelo a partir de um ou mais PDFs (RF-004 e RF-005)."""

    __tablename__ = "resumos"

    id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), primary_key=True, default=uuid.uuid4)
    usuario_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("usuarios.id", ondelete="CASCADE"), index=True
    )
    conteudo: Mapped[str] = mapped_column(Text)
    # Verdadeiro se só o início do texto extraído coube no limite enviado ao modelo
    entrada_truncada: Mapped[bool] = mapped_column(Boolean, default=False, server_default="false")
    criado_em: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())

    origens: Mapped[list["ResumoArquivo"]] = relationship(
        order_by="ResumoArquivo.posicao", lazy="selectin", cascade="all, delete-orphan"
    )


class ResumoArquivo(Base):
    """PDF de origem de um resumo. O nome é copiado para o resumo continuar legível depois
    que o PDF for excluído; nesse caso, `arquivo_id` vira NULL."""

    __tablename__ = "resumos_arquivos"

    resumo_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("resumos.id", ondelete="CASCADE"), primary_key=True
    )
    posicao: Mapped[int] = mapped_column(SmallInteger, primary_key=True)
    arquivo_id: Mapped[uuid.UUID | None] = mapped_column(
        ForeignKey("arquivos.id", ondelete="SET NULL"), index=True
    )
    nome: Mapped[str] = mapped_column(String(255))

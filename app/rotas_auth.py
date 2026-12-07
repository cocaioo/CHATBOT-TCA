"""Rotas de registro, login e perfil do usuário (RF-001)."""

import uuid
from datetime import datetime
from typing import Annotated

import anyio
from fastapi import APIRouter, Depends, File, Form, HTTPException, Request, Response, UploadFile, status
from fastapi.responses import FileResponse
from pydantic import AfterValidator, BaseModel, EmailStr, StringConstraints, model_validator
from sqlalchemy import select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession

from .auth import (
    encerrar_outras_sessoes, encerrar_sessao, gerar_hash_senha, iniciar_sessao, liberar_conexao,
    obter_usuario_atual, verificar_senha,
)
from .config import config
from .db import obter_db
from .models import Usuario
from .rotas_arquivos import conferir_espaco_livre

router_auth = APIRouter(prefix="/auth", tags=["Autenticação"])
router_usuarios = APIRouter(prefix="/usuarios", tags=["Perfil"])

MSG_LOGIN_INVALIDO = "Usuário ou senha inválidos."
MSG_SENHA_ATUAL = "Senha atual incorreta."
URL_IMAGEM = "/usuarios/eu/imagem"

NomeCompleto = Annotated[str, StringConstraints(strip_whitespace=True, min_length=2, max_length=120)]
Username = Annotated[
    str, StringConstraints(strip_whitespace=True, to_lower=True, pattern=r"^[A-Za-z0-9_.]{3,30}$")
]
Email = Annotated[EmailStr, AfterValidator(str.lower)]
Senha = Annotated[str, StringConstraints(min_length=8, max_length=128)]
Descricao = Annotated[str, StringConstraints(strip_whitespace=True, max_length=500)]


class LoginEntrada(BaseModel):
    login: Annotated[
        str, StringConstraints(strip_whitespace=True, to_lower=True, min_length=1, max_length=254)
    ]
    senha: Annotated[str, StringConstraints(min_length=1, max_length=128)]


class PerfilEntrada(BaseModel):
    """Só os campos enviados são alterados; `descricao: null` apaga a descrição."""

    nome_completo: NomeCompleto | None = None
    username: Username | None = None
    email: Email | None = None
    descricao: Descricao | None = None

    @model_validator(mode="after")
    def _obrigatorios_nao_nulos(self):
        for campo in ("nome_completo", "username", "email"):
            if campo in self.model_fields_set and getattr(self, campo) is None:
                raise ValueError(f"{campo} não pode ser nulo")
        return self


class TrocaSenhaEntrada(BaseModel):
    senha_atual: Annotated[str, StringConstraints(min_length=1, max_length=128)]
    senha_nova: Senha


class UsuarioSaida(BaseModel):
    id: uuid.UUID
    nome_completo: str
    username: str
    email: str
    descricao: str | None
    imagem_perfil_url: str | None
    criado_em: datetime


def _saida(usuario: Usuario) -> UsuarioSaida:
    return UsuarioSaida(
        id=usuario.id,
        nome_completo=usuario.nome_completo,
        username=usuario.username,
        email=usuario.email,
        descricao=usuario.descricao,
        imagem_perfil_url=URL_IMAGEM if usuario.imagem_perfil else None,
        criado_em=usuario.criado_em,
    )


async def _conferir_disponibilidade(
    db: AsyncSession, username: str | None, email: str | None, ignorar: uuid.UUID | None = None
) -> None:
    for coluna, valor, mensagem in (
        (Usuario.username, username, "Este username já está em uso."),
        (Usuario.email, email, "Este email já está cadastrado."),
    ):
        if valor is None:
            continue
        consulta = select(Usuario.id).where(coluna == valor)
        if ignorar is not None:
            consulta = consulta.where(Usuario.id != ignorar)
        if await db.scalar(consulta) is not None:
            raise HTTPException(status_code=status.HTTP_409_CONFLICT, detail=mensagem)


def _recusar_outro_site(request: Request) -> None:
    """Recusa o cadastro enviado por outro site (CSRF de login). Como o cadastro é um
    formulário, qualquer página consegue enviá-lo sem passar pelo CORS, e o cookie da resposta
    logaria o visitante numa conta criada por quem montou a página: os PDFs que ele enviasse
    depois iriam para essa conta. Os navegadores (desde 2023 em todos os principais) informam
    em Sec-Fetch-Site de onde veio a requisição; sem o cabeçalho (curl, scripts, navegadores
    antigos), ela é aceita."""
    if request.headers.get("sec-fetch-site", "same-origin") not in ("same-origin", "none"):
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="Cadastro recusado: o formulário foi enviado por outro site.",
        )


async def _salvar(db: AsyncSession) -> None:
    """Commit que trata a corrida entre dois cadastros simultâneos com os mesmos dados."""
    try:
        await db.commit()
    except IntegrityError:
        await db.rollback()
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT, detail="Username ou email já está em uso."
        ) from None


# --- Autenticação ---


@router_auth.post(
    "/registro", status_code=status.HTTP_201_CREATED, response_model=UsuarioSaida,
    summary="Cadastrar um usuário (já entra logado)",
    dependencies=[Depends(_recusar_outro_site)],
    responses={
        403: {"description": "Formulário enviado por outro site"},
        409: {"description": "Username ou email já cadastrado"},
        413: {"description": "Imagem maior que o limite"},
        415: {"description": "Formato de imagem não suportado (use PNG, JPEG ou WebP)"},
        507: {"description": "Servidor sem espaço em disco para a imagem"},
    },
)
async def registrar(
    request: Request,
    response: Response,
    nome_completo: Annotated[NomeCompleto, Form()],
    username: Annotated[Username, Form()],
    email: Annotated[Email, Form()],
    senha: Annotated[Senha, Form()],
    descricao: Annotated[Descricao | None, Form()] = None,
    imagem: Annotated[
        UploadFile | None, File(description="Imagem de perfil opcional: PNG, JPEG ou WebP, até 2 MB")
    ] = None,
    db: AsyncSession = Depends(obter_db),
):
    """Formulário (`multipart/form-data`). Com imagem inválida, a conta não é criada."""
    imagem_lida = await _ler_imagem(imagem) if imagem is not None else None
    await _conferir_disponibilidade(db, username, email)
    await liberar_conexao(db)
    usuario = Usuario(
        id=uuid.uuid4(),  # gerado aqui para dar nome à imagem antes de gravar a conta
        nome_completo=nome_completo,
        username=username,
        email=email,
        senha_hash=await gerar_hash_senha(senha),
        descricao=descricao or None,
    )
    if imagem_lida is not None:
        usuario.imagem_perfil = await _gravar_imagem(usuario.id, *imagem_lida)
    db.add(usuario)
    try:
        await _salvar(db)
    except BaseException:
        if usuario.imagem_perfil:  # a conta não foi criada: a imagem não pode ficar no disco
            await _apagar_imagem(usuario.imagem_perfil)
        raise
    await db.refresh(usuario)  # carrega criado_em, gerado pelo banco
    await iniciar_sessao(db, request, response, usuario.id)
    return _saida(usuario)


@router_auth.post(
    "/login", response_model=UsuarioSaida, summary="Entrar com username ou email",
    responses={401: {"description": MSG_LOGIN_INVALIDO}},
)
async def login(
    entrada: LoginEntrada, request: Request, response: Response,
    db: AsyncSession = Depends(obter_db),
):
    coluna = Usuario.email if "@" in entrada.login else Usuario.username
    usuario = await db.scalar(select(Usuario).where(coluna == entrada.login))
    await liberar_conexao(db)
    # Sempre verifica um hash (mesmo sem usuário) para não revelar quem está cadastrado.
    if not await verificar_senha(usuario.senha_hash if usuario else None, entrada.senha):
        raise HTTPException(status_code=status.HTTP_401_UNAUTHORIZED, detail=MSG_LOGIN_INVALIDO)
    await iniciar_sessao(db, request, response, usuario.id)
    return _saida(usuario)


@router_auth.post("/logout", status_code=status.HTTP_204_NO_CONTENT, summary="Sair")
async def logout(request: Request, response: Response, db: AsyncSession = Depends(obter_db)):
    await encerrar_sessao(request, response, db)


@router_auth.get("/eu", response_model=UsuarioSaida, summary="Consultar o usuário logado")
async def eu(usuario: Usuario = Depends(obter_usuario_atual)):
    return _saida(usuario)


# --- Perfil ---


@router_usuarios.patch(
    "/eu", response_model=UsuarioSaida, summary="Editar o perfil",
    responses={409: {"description": "Username ou email já cadastrado"}},
)
async def editar_perfil(
    entrada: PerfilEntrada,
    usuario: Usuario = Depends(obter_usuario_atual),
    db: AsyncSession = Depends(obter_db),
):
    dados = entrada.model_dump(exclude_unset=True)
    await _conferir_disponibilidade(db, dados.get("username"), dados.get("email"), ignorar=usuario.id)
    if "descricao" in dados:
        dados["descricao"] = dados["descricao"] or None
    for campo, valor in dados.items():
        setattr(usuario, campo, valor)
    await _salvar(db)
    return _saida(usuario)


@router_usuarios.put(
    "/eu/senha", status_code=status.HTTP_204_NO_CONTENT, summary="Trocar a senha",
    responses={400: {"description": MSG_SENHA_ATUAL}},
)
async def trocar_senha(
    entrada: TrocaSenhaEntrada,
    request: Request,
    usuario: Usuario = Depends(obter_usuario_atual),
    db: AsyncSession = Depends(obter_db),
):
    """Encerra as sessões de outros dispositivos; a sessão atual continua válida."""
    await liberar_conexao(db)
    if not await verificar_senha(usuario.senha_hash, entrada.senha_atual):
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail=MSG_SENHA_ATUAL)
    usuario.senha_hash = await gerar_hash_senha(entrada.senha_nova)
    await encerrar_outras_sessoes(request, db, usuario.id)
    await db.commit()


# --- Imagem de perfil ---

_TIPOS_IMAGEM = {"png": "image/png", "jpg": "image/jpeg", "webp": "image/webp"}


def _detectar_formato(dados: bytes) -> str | None:
    """Confere o conteúdo (não o nome nem o Content-Type, que o cliente pode forjar)."""
    if dados.startswith(b"\x89PNG\r\n\x1a\n"):
        return "png"
    if dados.startswith(b"\xff\xd8\xff"):
        return "jpg"
    if dados[:4] == b"RIFF" and dados[8:12] == b"WEBP":
        return "webp"
    return None


def _diretorio_imagens() -> anyio.Path:
    return anyio.Path(config.diretorio_dados) / "imagens_perfil"


async def _ler_imagem(arquivo: UploadFile) -> tuple[bytes, str]:
    """Devolve o conteúdo e o formato da imagem, ou responde 413 (grande demais) ou 415."""
    limite = config.imagem_perfil_max_bytes
    dados = await arquivo.read(limite + 1)
    if len(dados) > limite:
        raise HTTPException(
            status_code=status.HTTP_413_CONTENT_TOO_LARGE,
            detail=f"A imagem deve ter no máximo {limite // (1024 * 1024)} MB.",
        )
    formato = _detectar_formato(dados)
    if formato is None:
        raise HTTPException(
            status_code=status.HTTP_415_UNSUPPORTED_MEDIA_TYPE,
            detail="Formato não suportado. Envie uma imagem PNG, JPEG ou WebP.",
        )
    return dados, formato


async def _apagar_imagem(nome: str) -> None:
    # Protegido do cancelamento: um arquivo que nenhuma conta aponta nunca mais seria apagado.
    with anyio.CancelScope(shield=True):
        await (_diretorio_imagens() / nome).unlink(missing_ok=True)


async def _gravar_imagem(usuario_id: uuid.UUID, dados: bytes, formato: str) -> str:
    """Grava a imagem e devolve o nome do arquivo. Cada envio ganha um nome novo, para nunca
    sobrescrever a imagem atual antes de o banco confirmar a troca. Se a gravação falhar no
    meio (disco cheio, cancelamento), o arquivo parcial é apagado."""
    diretorio = _diretorio_imagens()
    await diretorio.mkdir(parents=True, exist_ok=True)
    conferir_espaco_livre(len(dados))
    # Nome gerado pelo servidor: o nome enviado pelo cliente nunca vira caminho no disco.
    nome = f"{usuario_id}-{uuid.uuid4().hex[:12]}.{formato}"
    try:
        await (diretorio / nome).write_bytes(dados)
    except BaseException:
        await _apagar_imagem(nome)
        raise
    return nome


async def _trocar_imagem(db: AsyncSession, usuario: Usuario, nome: str | None) -> None:
    """Grava a nova imagem (ou nenhuma) no banco e só então apaga a anterior do disco.
    Se o commit falhar, quem é apagada é a nova, e a anterior continua valendo. A linha do
    usuário fica travada até o commit: em duas trocas simultâneas, a segunda espera e enxerga
    a imagem gravada pela primeira, que assim também é apagada em vez de ficar esquecida."""
    try:
        anterior = await db.scalar(
            select(Usuario.imagem_perfil).where(Usuario.id == usuario.id).with_for_update()
        )
        usuario.imagem_perfil = nome
        await db.commit()
    except BaseException:
        if nome:
            await _apagar_imagem(nome)
        raise
    if anterior:
        await _apagar_imagem(anterior)


@router_usuarios.put(
    "/eu/imagem", response_model=UsuarioSaida, summary="Enviar a imagem de perfil",
    responses={
        413: {"description": "Imagem maior que o limite"},
        415: {"description": "Formato não suportado (use PNG, JPEG ou WebP)"},
        507: {"description": "Servidor sem espaço em disco"},
    },
)
async def enviar_imagem(
    arquivo: UploadFile,
    usuario: Usuario = Depends(obter_usuario_atual),
    db: AsyncSession = Depends(obter_db),
):
    await _trocar_imagem(db, usuario, await _gravar_imagem(usuario.id, *await _ler_imagem(arquivo)))
    return _saida(usuario)


@router_usuarios.get(
    "/eu/imagem", response_class=FileResponse, summary="Baixar a imagem de perfil",
    responses={404: {"description": "Usuário sem imagem de perfil"}},
)
async def obter_imagem(usuario: Usuario = Depends(obter_usuario_atual)):
    caminho = _diretorio_imagens() / (usuario.imagem_perfil or "")
    if not usuario.imagem_perfil or not await caminho.is_file():
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Sem imagem de perfil.")
    formato = usuario.imagem_perfil.rsplit(".", 1)[-1]
    return FileResponse(
        str(caminho), media_type=_TIPOS_IMAGEM[formato], headers={"Cache-Control": "private, no-cache"}
    )


@router_usuarios.delete(
    "/eu/imagem", status_code=status.HTTP_204_NO_CONTENT, summary="Remover a imagem de perfil"
)
async def remover_imagem(
    usuario: Usuario = Depends(obter_usuario_atual), db: AsyncSession = Depends(obter_db)
):
    await _trocar_imagem(db, usuario, None)

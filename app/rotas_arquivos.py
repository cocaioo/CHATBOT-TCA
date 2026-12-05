"""Upload e gerenciamento de PDFs (RF-002 e RF-003).

O PDF vai no corpo da requisição (não em multipart). Assim a rota não declara o arquivo como
parâmetro, e o FastAPI roda a autenticação ANTES de ler o corpo: sem login, a resposta é 401
e nada é gravado. Com `UploadFile`, o FastAPI gravaria o arquivo inteiro em disco temporário
antes de conferir o login. O corpo é lido em pedaços, gravado direto no disco e contado; nunca
fica inteiro na memória.

Para o disco não encher (o PostgreSQL fica no mesmo disco), cada usuário tem uma cota e todo
envio exige uma reserva mínima de espaço livre.
"""

import logging
import shutil
import uuid
from collections.abc import Sequence
from datetime import datetime
from typing import Annotated

import anyio
from fastapi import APIRouter, Depends, HTTPException, Query, Request, status
from fastapi.responses import FileResponse, JSONResponse, Response
from pydantic import BaseModel, ConfigDict
from sqlalchemy import delete, func, select, true
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import aliased
from starlette.requests import ClientDisconnect

from .auth import liberar_conexao, obter_usuario_atual
from .config import config
from .db import SessionLocal, obter_db
from .models import Arquivo, Usuario

logger = logging.getLogger(__name__)
router = APIRouter(prefix="/arquivos", tags=["Arquivos"])

ASSINATURA_PDF = b"%PDF-"
NOME_PADRAO = "documento.pdf"
MB = 1024 * 1024
ARQUIVOS_POR_PAGINA = 10


class ArquivoSaida(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: uuid.UUID
    nome: str
    tamanho_bytes: int
    enviado_em: datetime


class ListaArquivosSaida(BaseModel):
    arquivos: list[ArquivoSaida]
    total: int
    usado_bytes: int
    cota_bytes: int


def _diretorio() -> anyio.Path:
    return anyio.Path(config.diretorio_dados) / "pdfs"


def _caminho(arquivo_id: uuid.UUID) -> anyio.Path:
    return _diretorio() / f"{arquivo_id}.pdf"


def _limpar_nome(nome: str | None) -> str:
    """Nome só para exibição: sem diretórios nem caracteres de controle, terminado em .pdf."""
    nome = (nome or "").replace("\\", "/").rsplit("/", 1)[-1]
    nome = "".join(c for c in nome if c.isprintable()).strip()
    if not nome:
        return NOME_PADRAO
    if not nome.lower().endswith(".pdf"):
        nome = nome[:251] + ".pdf"
    return nome[:255]


def _erro_tamanho() -> HTTPException:
    return HTTPException(
        status_code=status.HTTP_413_CONTENT_TOO_LARGE,
        detail=f"O arquivo deve ter no máximo {config.pdf_max_bytes // MB} MB.",
    )


def _erro_cota() -> HTTPException:
    return HTTPException(
        status_code=status.HTTP_413_CONTENT_TOO_LARGE,
        detail=f"Este envio ultrapassa sua cota de {config.cota_usuario_bytes // MB} MB em arquivos.",
    )


def _erro_formato() -> HTTPException:
    return HTTPException(
        status_code=status.HTTP_415_UNSUPPORTED_MEDIA_TYPE,
        detail="O arquivo enviado não é um PDF.",
    )


def _erro_arquivo_inexistente() -> HTTPException:
    return HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Arquivo não encontrado.")


async def _bytes_usados(db: AsyncSession, usuario_id: uuid.UUID) -> int:
    return await db.scalar(
        select(func.coalesce(func.sum(Arquivo.tamanho_bytes), 0)).where(Arquivo.usuario_id == usuario_id)
    )


def _conferir_espaco_livre(tamanho_previsto: int) -> None:
    """Recusa o envio se ele deixaria o disco abaixo da reserva. A reserva também absorve
    envios simultâneos, que conferem o espaço antes de começar a gravar."""
    livre = shutil.disk_usage(config.diretorio_dados).free
    if livre - tamanho_previsto < config.reserva_disco_bytes:
        logger.warning("Upload recusado por falta de espaço em disco (%d MB livres)", livre // MB)
        raise HTTPException(
            status_code=status.HTTP_507_INSUFFICIENT_STORAGE,
            detail="O servidor está sem espaço para novos arquivos. Tente novamente mais tarde.",
        )


async def _receber_pdf(request: Request, destino: anyio.Path, disponivel_na_cota: int) -> int:
    """Grava o corpo em `destino` e devolve o tamanho. Para no primeiro sinal de problema
    (tamanho, cota ou início diferente de %PDF-) e apaga o arquivo parcial."""
    limite = min(config.pdf_max_bytes, disponivel_na_cota)
    declarado = request.headers.get("content-length", "")
    if declarado.isdigit():
        if int(declarado) > config.pdf_max_bytes:
            raise _erro_tamanho()  # recusa sem ler nada
        if int(declarado) > disponivel_na_cota:
            raise _erro_cota()
    _conferir_espaco_livre(int(declarado) if declarado.isdigit() else config.pdf_max_bytes)

    parcial = destino.with_suffix(".parcial")
    total = 0
    inicio = b""
    try:
        async with await anyio.open_file(parcial, "wb") as saida:
            async for pedaco in request.stream():
                total += len(pedaco)
                if total > limite:
                    raise _erro_tamanho() if total > config.pdf_max_bytes else _erro_cota()
                if len(inicio) < len(ASSINATURA_PDF):
                    inicio += pedaco[: len(ASSINATURA_PDF) - len(inicio)]
                    if len(inicio) == len(ASSINATURA_PDF) and inicio != ASSINATURA_PDF:
                        raise _erro_formato()
                await saida.write(pedaco)
        if inicio != ASSINATURA_PDF:  # vazio ou curto demais
            raise _erro_formato()
        await parcial.rename(destino)
    except BaseException as erro:
        with anyio.CancelScope(shield=True):
            await parcial.unlink(missing_ok=True)
        if isinstance(erro, ClientDisconnect):
            # O cliente fechou a aba ou perdeu a conexão: não é erro do servidor, e ninguém
            # vai receber a resposta. Evita um traceback de "erro" no log a cada envio abortado.
            raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail="Envio interrompido.") from None
        raise
    return total


async def remover_envios_incompletos() -> int:
    """Chamada na inicialização: apaga os `.parcial` deixados por um processo que morreu no
    meio de um envio (por exemplo, falta de memória). Seguro porque a aplicação roda num único
    processo: na inicialização, não há envio em andamento."""
    removidos = 0
    if await _diretorio().is_dir():
        async for parcial in _diretorio().glob("*.parcial"):
            await parcial.unlink(missing_ok=True)
            removidos += 1
    if removidos:
        logger.info("Envios incompletos removidos: %d", removidos)
    return removidos


async def _reconciliar_exclusao(db: AsyncSession, arquivo_id: uuid.UUID) -> None:
    # A linha é travada enquanto o PDF é restaurado, pois outra exclusão pode estar pendente.
    existe = await db.scalar(select(Arquivo.id).where(Arquivo.id == arquivo_id).with_for_update())
    caminho = _caminho(arquivo_id)
    pendente = caminho.with_suffix(".excluindo")
    if existe is None:
        await pendente.unlink(missing_ok=True)
    else:
        try:
            await pendente.rename(caminho)
        except FileNotFoundError:
            pass


async def recuperar_exclusoes_incompletas() -> None:
    """Conclui ou desfaz exclusões pendentes conforme o estado no banco."""
    if await _diretorio().is_dir():
        async for pendente in _diretorio().glob("*.excluindo"):
            try:
                arquivo_id = uuid.UUID(pendente.stem)
            except ValueError:
                continue
            if pendente != _caminho(arquivo_id).with_suffix(".excluindo"):
                continue
            try:
                async with SessionLocal() as db:
                    await _reconciliar_exclusao(db, arquivo_id)
            except OSError:
                logger.exception("Não foi possível recuperar a exclusão do PDF %s", arquivo_id)


@router.post(
    "", status_code=status.HTTP_201_CREATED, response_model=ArquivoSaida,
    summary="Enviar um PDF (até 50 MB)",
    openapi_extra={
        "requestBody": {
            "required": True,
            "description": "O conteúdo do PDF, direto no corpo (não em multipart).",
            "content": {"application/pdf": {"schema": {"type": "string", "format": "binary"}}},
        }
    },
    responses={
        401: {"description": "Sem login (nada é gravado)"},
        413: {"description": "Arquivo maior que 50 MB ou cota do usuário excedida"},
        415: {"description": "O conteúdo não é um PDF"},
        507: {"description": "Servidor sem espaço em disco"},
    },
)
async def enviar_pdf(
    request: Request,
    nome: Annotated[str | None, Query(max_length=255, description="Nome original, para exibição")] = None,
    usuario: Usuario = Depends(obter_usuario_atual),
    db: AsyncSession = Depends(obter_db),
):
    """O tipo é conferido pelo conteúdo (precisa começar com `%PDF-`); o nome e o
    `Content-Type` enviados não são considerados. Cada usuário tem uma cota de 500 MB."""
    disponivel_na_cota = config.cota_usuario_bytes - await _bytes_usados(db, usuario.id)
    # O envio pode demorar minutos: não segura uma conexão do banco enquanto isso.
    await liberar_conexao(db)
    await _diretorio().mkdir(parents=True, exist_ok=True)

    arquivo_id = uuid.uuid4()
    destino = _caminho(arquivo_id)
    tamanho = await _receber_pdf(request, destino, disponivel_na_cota)

    try:
        # Trava a linha do usuário: envios simultâneos do mesmo usuário conferem a cota um de
        # cada vez, com os arquivos já gravados pelos outros.
        await db.execute(select(Usuario.id).where(Usuario.id == usuario.id).with_for_update())
        if await _bytes_usados(db, usuario.id) + tamanho > config.cota_usuario_bytes:
            raise _erro_cota()
        arquivo = Arquivo(id=arquivo_id, usuario_id=usuario.id, nome=_limpar_nome(nome), tamanho_bytes=tamanho)
        db.add(arquivo)
        await db.commit()
    except BaseException:
        with anyio.CancelScope(shield=True):
            await db.rollback()
            await destino.unlink(missing_ok=True)
        raise
    # Fora do try: daqui em diante a linha e o arquivo já existem, e uma falha aqui não pode
    # apagar o PDF de um registro já gravado.
    await db.refresh(arquivo)  # carrega enviado_em, gerado pelo banco
    return arquivo


async def obter_arquivos_do_usuario(
    db: AsyncSession, arquivo_ids: Sequence[uuid.UUID], usuario: Usuario, *, travar_para_leitura: bool = False,
) -> list[Arquivo]:
    """Resolve toda a seleção na ordem recebida ou responde 404 se faltar algum PDF."""
    if not arquivo_ids:
        return []

    consulta = select(Arquivo).where(Arquivo.id.in_(arquivo_ids), Arquivo.usuario_id == usuario.id)
    if travar_para_leitura:
        consulta = consulta.with_for_update(read=True)
    arquivos = await db.scalars(consulta)
    por_id = {arquivo.id: arquivo for arquivo in arquivos}
    try:
        return [por_id[arquivo_id] for arquivo_id in arquivo_ids]
    except KeyError:
        raise _erro_arquivo_inexistente() from None


async def localizar_pdf(arquivo_id: uuid.UUID) -> anyio.Path:
    """Caminho do PDF no disco, ou 404. Chame com a linha do arquivo travada para leitura,
    para a exclusão não remover o PDF enquanto ele é lido."""
    caminho = _caminho(arquivo_id)
    if not await caminho.is_file():
        # Se o registro sobreviveu ao rollback, o PDF pode ainda estar com o nome temporário.
        caminho = caminho.with_suffix(".excluindo")
        if not await caminho.is_file():
            raise _erro_arquivo_inexistente()
    return caminho


@router.get(
    "", response_model=ListaArquivosSaida, summary="Listar os PDFs do usuário",
    responses={401: {"description": "Sem login"}},
)
async def listar_arquivos(
    deslocamento: Annotated[int, Query(ge=0, le=2**63 - 1, description="Quantidade de arquivos a pular")] = 0,
    usuario: Usuario = Depends(obter_usuario_atual),
    db: AsyncSession = Depends(obter_db),
):
    do_usuario = Arquivo.usuario_id == usuario.id
    totais = select(
        func.count().label("total"), func.coalesce(func.sum(Arquivo.tamanho_bytes), 0).label("usado_bytes")
    ).where(do_usuario).subquery()
    pagina = (
        select(Arquivo).where(do_usuario).order_by(Arquivo.enviado_em.desc(), Arquivo.id.desc())
        .limit(ARQUIVOS_POR_PAGINA).offset(deslocamento).subquery()
    )
    arquivo = aliased(Arquivo, pagina)
    # O LEFT JOIN mantém os totais em páginas vazias e lê a cota na mesma consulta da página.
    resultado = await db.execute(
        select(arquivo, totais.c.total, totais.c.usado_bytes)
        .select_from(totais.outerjoin(pagina, true()))
        .order_by(arquivo.enviado_em.desc(), arquivo.id.desc())
    )
    linhas = resultado.all()
    _, total, usado_bytes = linhas[0]
    return {
        "arquivos": [item for item, _, _ in linhas if item is not None],
        "total": total,
        "usado_bytes": usado_bytes,
        "cota_bytes": config.cota_usuario_bytes,
    }


@router.get(
    "/{arquivo_id}", response_model=ArquivoSaida, summary="Consultar os dados de um PDF",
    responses={404: {"description": "Arquivo inexistente ou de outro usuário"}},
)
async def consultar_arquivo(
    arquivo_id: uuid.UUID,
    usuario: Usuario = Depends(obter_usuario_atual),
    db: AsyncSession = Depends(obter_db),
):
    arquivo, = await obter_arquivos_do_usuario(db, [arquivo_id], usuario)
    return arquivo


@router.get(
    "/{arquivo_id}/pdf", response_class=FileResponse, summary="Baixar ou visualizar um PDF",
    responses={404: {"description": "Arquivo inexistente ou de outro usuário"}},
)
async def baixar_arquivo(
    arquivo_id: uuid.UUID,
    usuario: Usuario = Depends(obter_usuario_atual),
    db: AsyncSession = Depends(obter_db),
):
    # A exclusão espera o FileResponse terminar de ler, com a sessão aberta até o fim da resposta.
    arquivo, = await obter_arquivos_do_usuario(db, [arquivo_id], usuario, travar_para_leitura=True)
    caminho = await localizar_pdf(arquivo.id)
    return FileResponse(
        str(caminho),
        media_type="application/pdf",
        filename=arquivo.nome,
        content_disposition_type="inline",  # o navegador abre o PDF em vez de baixar
        headers={"Cache-Control": "private, no-cache", "X-Content-Type-Options": "nosniff"},
    )


@router.delete(
    "/{arquivo_id}", status_code=status.HTTP_204_NO_CONTENT, summary="Excluir um PDF do usuário",
    responses={
        202: {"description": "PDF removido da conta, com remoção física pendente"},
        401: {"description": "Sem login"},
        404: {"description": "Arquivo inexistente ou de outro usuário"},
    },
)
async def excluir_arquivo(
    arquivo_id: uuid.UUID,
    usuario: Usuario = Depends(obter_usuario_atual),
    db: AsyncSession = Depends(obter_db),
) -> Response:
    removido = await db.scalar(
        delete(Arquivo).where(Arquivo.id == arquivo_id, Arquivo.usuario_id == usuario.id).returning(Arquivo.id)
    )
    if removido is None:
        raise _erro_arquivo_inexistente()

    caminho = _caminho(arquivo_id)
    pendente = caminho.with_suffix(".excluindo")
    with anyio.CancelScope(shield=True):
        # Renomeia antes do commit para poder restaurar o PDF se a transação falhar.
        try:
            await caminho.rename(pendente)
        except FileNotFoundError:
            pass  # O registro ainda pode ser removido para liberar a cota.

        try:
            await db.commit()
        except BaseException:
            try:
                await db.rollback()
                await _reconciliar_exclusao(db, arquivo_id)
            except Exception:
                logger.exception("Não foi possível recuperar a exclusão do PDF %s", arquivo_id)
            raise

        try:
            await pendente.unlink(missing_ok=True)
        except OSError:
            logger.exception("PDF %s pendente de remoção na próxima limpeza", arquivo_id)
            return JSONResponse(
                status_code=status.HTTP_202_ACCEPTED,
                content={"detail": "PDF removido da conta. A remoção do disco está pendente."},
            )
    return Response(status_code=status.HTTP_204_NO_CONTENT)

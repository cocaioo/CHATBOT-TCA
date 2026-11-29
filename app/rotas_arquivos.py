"""Upload e consulta de PDFs (RF-002).

O PDF vai no corpo da requisição (não em multipart). Assim a rota não declara o arquivo como
parâmetro, e o FastAPI roda a autenticação ANTES de ler o corpo: sem login, a resposta é 401
sem receber nada. Com `UploadFile`, o FastAPI gravaria o arquivo inteiro em disco temporário
antes de conferir o login. O corpo é lido em pedaços, gravado direto no disco e contado; nunca
fica inteiro na memória.
"""

import uuid
from datetime import datetime
from typing import Annotated

import anyio
from fastapi import APIRouter, Depends, HTTPException, Query, Request, status
from fastapi.responses import FileResponse
from pydantic import BaseModel, ConfigDict
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from .auth import liberar_conexao, obter_usuario_atual
from .config import config
from .db import obter_db
from .models import Arquivo, Usuario

router = APIRouter(prefix="/arquivos", tags=["Arquivos"])

ASSINATURA_PDF = b"%PDF-"
NOME_PADRAO = "documento.pdf"


class ArquivoSaida(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: uuid.UUID
    nome: str
    tamanho_bytes: int
    enviado_em: datetime


def _diretorio() -> anyio.Path:
    return anyio.Path(config.diretorio_dados) / "pdfs"


def _caminho(arquivo_id: uuid.UUID) -> anyio.Path:
    return _diretorio() / f"{arquivo_id}.pdf"


def _limpar_nome(nome: str | None) -> str:
    """Nome só para exibição: sem diretórios nem caracteres de controle."""
    nome = (nome or "").replace("\\", "/").rsplit("/", 1)[-1]
    nome = "".join(c for c in nome if c.isprintable()).strip()
    return nome[:255] or NOME_PADRAO


def _erro_tamanho() -> HTTPException:
    return HTTPException(
        status_code=status.HTTP_413_CONTENT_TOO_LARGE,
        detail=f"O arquivo deve ter no máximo {config.pdf_max_bytes // (1024 * 1024)} MB.",
    )


def _erro_formato() -> HTTPException:
    return HTTPException(
        status_code=status.HTTP_415_UNSUPPORTED_MEDIA_TYPE,
        detail="O arquivo enviado não é um PDF.",
    )


async def _receber_pdf(request: Request, destino: anyio.Path) -> int:
    """Grava o corpo em `destino` e devolve o tamanho. Para no primeiro sinal de problema
    (tamanho acima do limite ou início diferente de %PDF-) e apaga o arquivo parcial."""
    limite = config.pdf_max_bytes
    declarado = request.headers.get("content-length", "")
    if declarado.isdigit() and int(declarado) > limite:
        raise _erro_tamanho()  # recusa sem ler nada

    parcial = destino.with_suffix(".parcial")
    total = 0
    inicio = b""
    try:
        async with await anyio.open_file(parcial, "wb") as saida:
            async for pedaco in request.stream():
                total += len(pedaco)
                if total > limite:
                    raise _erro_tamanho()
                if len(inicio) < len(ASSINATURA_PDF):
                    inicio += pedaco[: len(ASSINATURA_PDF) - len(inicio)]
                    if len(inicio) == len(ASSINATURA_PDF) and inicio != ASSINATURA_PDF:
                        raise _erro_formato()
                await saida.write(pedaco)
        if inicio != ASSINATURA_PDF:  # vazio ou curto demais
            raise _erro_formato()
        await parcial.rename(destino)
    except BaseException:
        with anyio.CancelScope(shield=True):
            await parcial.unlink(missing_ok=True)
        raise
    return total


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
        401: {"description": "Sem login (o arquivo não é lido)"},
        413: {"description": "Arquivo maior que 50 MB"},
        415: {"description": "O conteúdo não é um PDF"},
    },
)
async def enviar_pdf(
    request: Request,
    nome: Annotated[str | None, Query(max_length=255, description="Nome original, para exibição")] = None,
    usuario: Usuario = Depends(obter_usuario_atual),
    db: AsyncSession = Depends(obter_db),
):
    """O tipo é conferido pelo conteúdo (precisa começar com `%PDF-`); o nome e o
    `Content-Type` enviados não são considerados."""
    # O envio pode demorar minutos: não segura uma conexão do banco enquanto isso.
    await liberar_conexao(db)
    await _diretorio().mkdir(parents=True, exist_ok=True)

    arquivo_id = uuid.uuid4()
    destino = _caminho(arquivo_id)
    tamanho = await _receber_pdf(request, destino)

    arquivo = Arquivo(id=arquivo_id, usuario_id=usuario.id, nome=_limpar_nome(nome), tamanho_bytes=tamanho)
    db.add(arquivo)
    try:
        await db.commit()
        await db.refresh(arquivo)  # carrega enviado_em, gerado pelo banco
    except BaseException:
        with anyio.CancelScope(shield=True):
            await destino.unlink(missing_ok=True)
        raise
    return arquivo


async def _obter_do_usuario(db: AsyncSession, arquivo_id: uuid.UUID, usuario: Usuario) -> Arquivo:
    """Arquivo de outro usuário responde 404, como se não existisse (não revela que existe)."""
    arquivo = await db.scalar(
        select(Arquivo).where(Arquivo.id == arquivo_id, Arquivo.usuario_id == usuario.id)
    )
    if arquivo is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Arquivo não encontrado.")
    return arquivo


@router.get(
    "/{arquivo_id}", response_model=ArquivoSaida, summary="Consultar os dados de um PDF",
    responses={404: {"description": "Arquivo inexistente ou de outro usuário"}},
)
async def consultar_arquivo(
    arquivo_id: uuid.UUID,
    usuario: Usuario = Depends(obter_usuario_atual),
    db: AsyncSession = Depends(obter_db),
):
    return await _obter_do_usuario(db, arquivo_id, usuario)


@router.get(
    "/{arquivo_id}/pdf", response_class=FileResponse, summary="Baixar ou visualizar um PDF",
    responses={404: {"description": "Arquivo inexistente ou de outro usuário"}},
)
async def baixar_arquivo(
    arquivo_id: uuid.UUID,
    usuario: Usuario = Depends(obter_usuario_atual),
    db: AsyncSession = Depends(obter_db),
):
    arquivo = await _obter_do_usuario(db, arquivo_id, usuario)
    caminho = _caminho(arquivo.id)
    if not await caminho.is_file():
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Arquivo não encontrado.")
    return FileResponse(
        str(caminho),
        media_type="application/pdf",
        filename=arquivo.nome,
        content_disposition_type="inline",  # o navegador abre o PDF em vez de baixar
        headers={"Cache-Control": "private, no-cache", "X-Content-Type-Options": "nosniff"},
    )

"""Autenticação de usuários (RF-001): senhas com Argon2 e sessões guardadas no servidor.

O cookie carrega um token aleatório; o banco guarda só o SHA-256 dele. Assim o logout
invalida a sessão de fato (basta apagar a linha) e um vazamento do banco não entrega
sessões válidas.
"""

import hashlib
import secrets
import uuid
from datetime import UTC, datetime, timedelta

import anyio.to_thread
from anyio import CapacityLimiter
from argon2 import PasswordHasher
from argon2.exceptions import InvalidHashError, VerificationError
from fastapi import Depends, HTTPException, Request, Response, status
from sqlalchemy import delete, select
from sqlalchemy.ext.asyncio import AsyncSession

from .config import config
from .db import obter_db
from .models import SessaoUsuario, Usuario

MSG_NAO_AUTENTICADO = "Autenticação necessária. Faça login."

# Parâmetros mínimos recomendados pela OWASP para Argon2id (19 MiB por hash). O padrão da
# biblioteca usa 64 MiB, e dezenas de logins simultâneos esgotariam a memória da t3.micro.
_hasher = PasswordHasher(memory_cost=19456, time_cost=2, parallelism=1)
# Limita quantos hashes rodam ao mesmo tempo; os demais esperam na fila.
_limitador_hash = CapacityLimiter(config.hash_senha_simultaneos)
# Usado quando o usuário não existe, para o login levar o mesmo tempo nos dois casos
# e não revelar quais usernames/emails estão cadastrados.
_HASH_FICTICIO = _hasher.hash(secrets.token_urlsafe(16))


async def gerar_hash_senha(senha: str) -> str:
    # Argon2 é caro de propósito; roda fora do event loop para não travar outras requisições.
    return await anyio.to_thread.run_sync(_hasher.hash, senha, limiter=_limitador_hash)


async def verificar_senha(senha_hash: str | None, senha: str) -> bool:
    def _verificar() -> bool:
        try:
            _hasher.verify(senha_hash or _HASH_FICTICIO, senha)
        except (VerificationError, InvalidHashError):
            return False
        return senha_hash is not None

    return await anyio.to_thread.run_sync(_verificar, limiter=_limitador_hash)


async def liberar_conexao(db: AsyncSession) -> None:
    """Devolve a conexão ao pool antes de calcular um hash, para quem espera na fila do
    Argon2 não segurar conexões do banco. É um commit (e não rollback) porque, com
    expire_on_commit=False, os objetos já carregados continuam utilizáveis."""
    await db.commit()


def _hash_token(token: str) -> str:
    return hashlib.sha256(token.encode()).hexdigest()


def _agora() -> datetime:
    return datetime.now(UTC)


async def iniciar_sessao(
    db: AsyncSession, request: Request, response: Response, usuario_id: uuid.UUID
) -> None:
    # Um novo login no mesmo navegador revoga a sessão anterior desse cookie, que de outro
    # modo continuaria válida no banco até expirar.
    anterior = request.cookies.get(config.cookie_auth_nome)
    if anterior:
        await db.execute(delete(SessaoUsuario).where(SessaoUsuario.token_hash == _hash_token(anterior)))
    token = secrets.token_urlsafe(32)
    db.add(SessaoUsuario(
        token_hash=_hash_token(token),
        usuario_id=usuario_id,
        expira_em=_agora() + timedelta(seconds=config.sessao_usuario_segundos),
    ))
    await db.commit()
    response.set_cookie(
        key=config.cookie_auth_nome,
        value=token,
        max_age=config.sessao_usuario_segundos,
        httponly=True,
        secure=config.cookie_secure,
        samesite="lax",
    )


async def encerrar_sessao(request: Request, response: Response, db: AsyncSession) -> None:
    token = request.cookies.get(config.cookie_auth_nome)
    if token:
        await db.execute(delete(SessaoUsuario).where(SessaoUsuario.token_hash == _hash_token(token)))
        await db.commit()
    response.delete_cookie(
        key=config.cookie_auth_nome, httponly=True, secure=config.cookie_secure, samesite="lax"
    )


async def encerrar_outras_sessoes(request: Request, db: AsyncSession, usuario_id: uuid.UUID) -> None:
    """Usado na troca de senha: derruba as sessões de outros dispositivos."""
    atual = _hash_token(request.cookies.get(config.cookie_auth_nome, ""))
    await db.execute(
        delete(SessaoUsuario).where(
            SessaoUsuario.usuario_id == usuario_id, SessaoUsuario.token_hash != atual
        )
    )


async def obter_usuario_atual(request: Request, db: AsyncSession = Depends(obter_db)) -> Usuario:
    """Dependência para rotas protegidas: devolve o usuário logado ou responde 401."""
    token = request.cookies.get(config.cookie_auth_nome)
    if token:
        usuario = await db.scalar(
            select(Usuario)
            .join(SessaoUsuario, SessaoUsuario.usuario_id == Usuario.id)
            .where(SessaoUsuario.token_hash == _hash_token(token), SessaoUsuario.expira_em > _agora())
        )
        if usuario is not None:
            return usuario
    raise HTTPException(status_code=status.HTTP_401_UNAUTHORIZED, detail=MSG_NAO_AUTENTICADO)


async def remover_sessoes_expiradas(db: AsyncSession) -> int:
    resultado = await db.execute(delete(SessaoUsuario).where(SessaoUsuario.expira_em <= _agora()))
    await db.commit()
    return resultado.rowcount or 0

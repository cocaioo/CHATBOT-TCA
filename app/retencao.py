"""Limpeza de conversas inativas, sessões expiradas e exclusões pendentes de PDFs."""

import asyncio
import logging
from datetime import timedelta

from sqlalchemy import delete, func
from sqlalchemy.ext.asyncio import AsyncSession

from .auth import remover_sessoes_expiradas
from .config import config
from .db import SessionLocal
from .models import Conversa
from .rotas_arquivos import recuperar_exclusoes_incompletas

logger = logging.getLogger(__name__)


async def remover_inativas(db: AsyncSession) -> int:
    """Apaga conversas inativas; as mensagens saem junto (ON DELETE CASCADE)."""
    limite = func.now() - timedelta(seconds=config.retencao_segundos)
    resultado = await db.execute(delete(Conversa).where(Conversa.ultima_atividade < limite))
    await db.commit()
    return resultado.rowcount or 0


async def laco_limpeza() -> None:
    while True:
        try:
            async with SessionLocal() as db:
                removidas = await remover_inativas(db)
                sessoes = await remover_sessoes_expiradas(db)
            if removidas:
                logger.info("Conversas inativas removidas: %d", removidas)
            if sessoes:
                logger.info("Sessões de login expiradas removidas: %d", sessoes)
            await recuperar_exclusoes_incompletas()
        except Exception:
            logger.exception("Falha na rotina de limpeza")
        await asyncio.sleep(config.intervalo_limpeza_segundos)

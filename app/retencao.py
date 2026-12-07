"""Limpeza de sessões de login expiradas e de exclusões pendentes de PDFs."""

import asyncio
import logging

from .auth import remover_sessoes_expiradas
from .config import config
from .db import SessionLocal
from .rotas_arquivos import recuperar_exclusoes_incompletas

logger = logging.getLogger(__name__)


async def laco_limpeza() -> None:
    while True:
        try:
            async with SessionLocal() as db:
                sessoes = await remover_sessoes_expiradas(db)
            if sessoes:
                logger.info("Sessões de login expiradas removidas: %d", sessoes)
            await recuperar_exclusoes_incompletas()
        except Exception:
            logger.exception("Falha na rotina de limpeza")
        await asyncio.sleep(config.intervalo_limpeza_segundos)

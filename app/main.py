import asyncio
import logging
from contextlib import asynccontextmanager, suppress
from pathlib import Path

from fastapi import FastAPI, Request
from fastapi.encoders import jsonable_encoder
from fastapi.exceptions import RequestValidationError
from fastapi.responses import FileResponse, JSONResponse
from fastapi.staticfiles import StaticFiles

from .db import engine
from .llm import criar_llm
from .monitoramento import coletar_metricas, laco_instancia, laco_metricas
from .models import Base
from .retencao import laco_limpeza
from .rotas import router
from .rotas_arquivos import recuperar_exclusoes_incompletas, remover_envios_incompletos
from .rotas_arquivos import router as router_arquivos
from .rotas_auth import router_auth, router_usuarios
from .rotas_resumos import router as router_resumos

logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(name)s: %(message)s")

DESCRICAO = """
Chatbot multiusuário com histórico persistente por conversa.

**Autenticação:** `POST /auth/registro` cadastra e já entra logado; `POST /auth/login` aceita
username ou email. A sessão de login fica no cookie `sessao_usuario` (`HttpOnly`, válido por
7 dias), separado do cookie da conversa. Pelo Swagger, o navegador envia o cookie sozinho.
`POST /auth/logout` encerra a sessão no servidor.

**Arquivos:** `POST /arquivos?nome=<nome>.pdf` recebe o PDF (até 50 MB) direto no corpo da
requisição; no Swagger, use o botão de escolher arquivo. O tipo é conferido pelo conteúdo.
Cada usuário tem uma cota de 500 MB em arquivos.

**Resumos:** `POST /resumos/arquivo` com `{"arquivo_id": "..."}` extrai o texto do PDF, gera o
resumo com o modelo e o guarda. `POST /resumos/integrado` com `{"arquivo_ids": [...]}` (de 2 a 10
PDFs) gera um único resumo consolidado. O resumo continua disponível mesmo depois que os PDFs são
excluídos.

**Sessão:** cada cliente tem uma única conversa, identificada por um cookie de sessão
(`HttpOnly`, válido por 1 hora sem atividade). Pelo Swagger, o navegador guarda e envia o
cookie automaticamente: basta usar os endpoints abaixo. Com `curl`, mantenha os cookies entre
chamadas (`curl -c cookies.txt -b cookies.txt ...`).

**Nova conversa:** `POST /conversa/nova` troca o cookie e interrompe a geração anterior.
O histórico anterior permanece no banco até expirar.

**Perguntas:** `POST /conversa/mensagens` responde por SSE (`text/event-stream`). O Swagger mostra
a resposta completa ao final; clientes de stream a recebem em partes. Enquanto uma resposta está
sendo gerada, outra pergunta na mesma conversa recebe HTTP 409.
"""


@asynccontextmanager
async def lifespan(app: FastAPI):
    async with engine.begin() as conexao:
        await conexao.run_sync(Base.metadata.create_all)
    app.state.llm = criar_llm()
    await remover_envios_incompletos()
    await recuperar_exclusoes_incompletas()
    limpeza = asyncio.create_task(laco_limpeza())
    app.state.metricas = coletar_metricas(cpu_inicial=True)
    metricas = asyncio.create_task(laco_metricas(app))
    instancia = asyncio.create_task(laco_instancia(app))
    yield
    limpeza.cancel()
    metricas.cancel()
    instancia.cancel()
    for tarefa in (limpeza, metricas, instancia):
        with suppress(asyncio.CancelledError):
            await tarefa
    await engine.dispose()


app = FastAPI(title="Chatbot TCA", description=DESCRICAO, version="0.1.0", lifespan=lifespan)


@app.exception_handler(RequestValidationError)
async def erro_validacao(request: Request, exc: RequestValidationError):
    """Igual ao 422 padrão do FastAPI, mas sem o campo "input": ele ecoa o valor recebido,
    o que devolveria (e espalharia por logs) a senha digitada. Em campo ausente, o "input"
    é o corpo inteiro, então a remoção vale para todos os erros."""
    erros = [{chave: valor for chave, valor in erro.items() if chave != "input"} for erro in exc.errors()]
    return JSONResponse(status_code=422, content={"detail": jsonable_encoder(erros)})


app.include_router(router_auth)
app.include_router(router_usuarios)
app.include_router(router_arquivos)
app.include_router(router_resumos)
app.include_router(router)


@app.get("/saude", tags=["Infraestrutura"], summary="Verificar se a aplicação está no ar")
async def saude():
    return {"status": "ok"}


@app.get("/api/metricas", tags=["Infraestrutura"], summary="Consultar métricas da instância")
async def metricas():
    from fastapi.responses import JSONResponse

    return JSONResponse(getattr(app.state, "metricas", {}), headers={"Cache-Control": "no-store"})


@app.get("/api/instancia", tags=["Infraestrutura"], summary="Consultar informações públicas da instância")
async def informacoes_instancia():
    from fastapi.responses import JSONResponse

    return JSONResponse(getattr(app.state, "instancia", {}), headers={"Cache-Control": "no-store"})


_STATIC_DIR = Path(__file__).parent / "static"


@app.get("/", include_in_schema=False)
async def frontend():
    return FileResponse(_STATIC_DIR / "index.html", media_type="text/html")


@app.get("/monitoramento", include_in_schema=False)
async def monitoramento():
    return FileResponse(_STATIC_DIR / "monitoramento.html", media_type="text/html")


app.mount("/static", StaticFiles(directory=_STATIC_DIR), name="static")

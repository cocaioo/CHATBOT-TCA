import asyncio
import uuid
from datetime import UTC, datetime, timedelta
from pathlib import Path
from types import SimpleNamespace

import anyio
import pytest
from fastapi import HTTPException
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app import retencao, rotas_arquivos
from app.config import config
from app.db import SessionLocal
from app.main import app
from app.models import Arquivo, Usuario
from app.rotas_arquivos import (
    obter_arquivos_do_usuario,
    recuperar_exclusoes_incompletas,
    remover_envios_incompletos,
)

PDF = b"%PDF-1.7\n1 0 obj\n<<>>\nendobj\n%%EOF\n"


def pasta() -> Path:
    return Path(config.diretorio_dados) / "pdfs"


def arquivos_no_disco() -> list[str]:
    return sorted(p.name for p in pasta().iterdir()) if pasta().exists() else []


async def logar(cliente, username="ana"):
    r = await cliente.post("/auth/registro", data={
        "nome_completo": "Usuária Teste", "username": username,
        "email": f"{username}@exemplo.com", "senha": "senha-forte-123",
    })
    assert r.status_code == 201
    return cliente


async def enviar(cliente, conteudo=PDF, nome="relatorio.pdf", **extra):
    params = {"nome": nome} if nome is not None else {}
    return await cliente.post("/arquivos", content=conteudo, params=params,
                              headers={"Content-Type": "application/pdf"}, **extra)


def corpo_vigiado(conteudo: bytes):
    """Corpo em streaming que registra se o servidor chegou a lê-lo."""
    estado = {"lido": False}

    async def gerar():
        estado["lido"] = True
        yield conteudo

    return gerar(), estado


# --- Upload ---


async def test_upload_de_pdf_grava_metadados_e_arquivo(cliente):
    await logar(cliente)
    r = await enviar(cliente)
    assert r.status_code == 201
    corpo = r.json()
    assert corpo["nome"] == "relatorio.pdf" and corpo["tamanho_bytes"] == len(PDF) and corpo["enviado_em"]

    assert arquivos_no_disco() == [f"{corpo['id']}.pdf"]
    assert (pasta() / f"{corpo['id']}.pdf").read_bytes() == PDF
    async with SessionLocal() as db:
        arquivo = await db.get(Arquivo, uuid.UUID(corpo["id"]))
    assert arquivo.nome == "relatorio.pdf" and arquivo.tamanho_bytes == len(PDF)


async def test_pdf_de_exatamente_50_mb_e_aceito(cliente):
    await logar(cliente)
    conteudo = b"%PDF-" + b"0" * (config.pdf_max_bytes - 5)
    r = await enviar(cliente, conteudo)
    assert r.status_code == 201 and r.json()["tamanho_bytes"] == config.pdf_max_bytes


async def test_pdf_acima_de_50_mb_e_recusado_sem_sobrar_arquivo(cliente):
    await logar(cliente)
    conteudo = b"%PDF-" + b"0" * (config.pdf_max_bytes - 4)
    r = await enviar(cliente, conteudo)
    assert r.status_code == 413
    assert arquivos_no_disco() == []
    async with SessionLocal() as db:
        assert await db.scalar(select(Arquivo)) is None


async def test_tamanho_declarado_acima_do_limite_e_recusado_sem_ler(cliente):
    await logar(cliente)
    corpo, estado = corpo_vigiado(PDF)
    r = await cliente.post("/arquivos", content=corpo,
                           headers={"Content-Length": str(config.pdf_max_bytes + 1)})
    assert r.status_code == 413 and not estado["lido"]


async def test_tamanho_real_e_conferido_mesmo_sem_content_length(cliente):
    await logar(cliente)
    metade = config.pdf_max_bytes // 2 + 1

    async def em_pedacos():  # sem Content-Length (envio "chunked")
        yield b"%PDF-" + b"0" * (metade - 5)
        yield b"0" * metade

    r = await cliente.post("/arquivos", content=em_pedacos())
    assert r.status_code == 413 and arquivos_no_disco() == []


async def test_sem_login_responde_401_sem_ler_o_arquivo(cliente):
    corpo, estado = corpo_vigiado(PDF)
    r = await cliente.post("/arquivos", content=corpo)
    assert r.status_code == 401 and not estado["lido"]
    assert arquivos_no_disco() == []


@pytest.mark.parametrize("conteudo", [
    b"<html><script>alert(1)</script></html>",  # renomeado para .pdf
    b"PK\x03\x04 arquivo zip",
    b"%PD",  # curto demais
    b"",
])
async def test_conteudo_que_nao_e_pdf_e_recusado(cliente, conteudo):
    await logar(cliente)
    r = await enviar(cliente, conteudo, nome="falso.pdf")
    assert r.status_code == 415
    assert arquivos_no_disco() == []


async def test_nome_e_limpo_e_so_serve_para_exibicao(cliente):
    await logar(cliente)
    casos = {
        "../../etc/passwd.pdf": "passwd.pdf",
        "C:\\Users\\ana\\Relatório Final.pdf": "Relatório Final.pdf",
        "  com\ttab.pdf  ": "comtab.pdf",
        None: "documento.pdf",
        "": "documento.pdf",
        "Relatório": "Relatório.pdf",
        "planilha.xlsx": "planilha.xlsx.pdf",
        "a" * 255: "a" * 251 + ".pdf",
    }
    for enviado, esperado in casos.items():
        r = await enviar(cliente, nome=enviado)
        assert r.status_code == 201 and r.json()["nome"] == esperado, enviado
        # No disco, o nome é sempre o ID gerado pelo servidor.
        assert (pasta() / f"{r.json()['id']}.pdf").exists()


async def test_envio_interrompido_nao_deixa_arquivo_parcial(cliente):
    await logar(cliente)

    class ConexaoCaiu(Exception):
        pass

    async def corpo_interrompido():
        yield PDF
        raise ConexaoCaiu

    with pytest.raises(ConexaoCaiu):
        await cliente.post("/arquivos", content=corpo_interrompido())
    assert arquivos_no_disco() == []


async def test_cliente_que_desconecta_nao_gera_erro_nem_arquivo(cliente):
    """Desconexão real (mensagem ASGI http.disconnect no meio do envio): sem arquivo parcial
    e sem exceção, que viraria traceback de erro no log do servidor."""
    await logar(cliente)
    mensagens = [{"type": "http.request", "body": PDF, "more_body": True}, {"type": "http.disconnect"}]
    enviados = []

    async def receive():
        return mensagens.pop(0) if mensagens else {"type": "http.disconnect"}

    async def send(mensagem):
        enviados.append(mensagem)

    cookie = f"{config.cookie_auth_nome}={cliente.cookies[config.cookie_auth_nome]}"
    scope = {
        "type": "http", "asgi": {"version": "3.0"}, "http_version": "1.1", "method": "POST",
        "scheme": "https", "path": "/arquivos", "raw_path": b"/arquivos", "root_path": "",
        "query_string": b"", "headers": [(b"host", b"teste"), (b"cookie", cookie.encode())],
        "client": ("127.0.0.1", 1234), "server": ("teste", 443),
    }
    await app(scope, receive, send)
    assert enviados[0]["status"] == 400
    assert arquivos_no_disco() == []


async def test_assinatura_dividida_entre_pedacos(cliente):
    await logar(cliente)

    def em_dois(primeiro, resto):
        async def gerar():
            yield primeiro
            yield resto
        return gerar()

    assert (await cliente.post("/arquivos", content=em_dois(b"%P", PDF[2:]))).status_code == 201
    assert (await cliente.post("/arquivos", content=em_dois(b"%P", b"X-falso"))).status_code == 415


async def test_content_type_enviado_e_ignorado(cliente):
    await logar(cliente)
    r = await cliente.post("/arquivos", content=PDF, headers={"Content-Type": "text/html"})
    assert r.status_code == 201


async def test_nome_longo_demais_e_recusado(cliente):
    await logar(cliente)
    assert (await enviar(cliente, nome="a" * 256)).status_code == 422


# --- Cota por usuário e espaço em disco ---


async def test_cota_por_usuario(novo_cliente, monkeypatch):
    monkeypatch.setattr(config, "cota_usuario_bytes", 2 * len(PDF))
    ana = await logar(novo_cliente(), "ana")
    bruno = await logar(novo_cliente(), "bruno")
    assert (await enviar(ana)).status_code == 201
    assert (await enviar(ana)).status_code == 201

    r = await enviar(ana)
    assert r.status_code == 413 and "cota" in r.json()["detail"]
    assert len(arquivos_no_disco()) == 2
    # A cota é de cada usuário.
    assert (await enviar(bruno)).status_code == 201


async def test_cota_excedida_pelo_tamanho_declarado_e_recusada_sem_ler(cliente, monkeypatch):
    monkeypatch.setattr(config, "cota_usuario_bytes", len(PDF))
    await logar(cliente)
    corpo, estado = corpo_vigiado(PDF)
    r = await cliente.post("/arquivos", content=corpo, headers={"Content-Length": str(len(PDF) + 1)})
    assert r.status_code == 413 and "cota" in r.json()["detail"] and not estado["lido"]


async def test_cota_excedida_durante_envio_sem_content_length(cliente, monkeypatch):
    monkeypatch.setattr(config, "cota_usuario_bytes", len(PDF))

    async def em_pedacos():
        yield PDF
        yield b"0"

    await logar(cliente)
    r = await cliente.post("/arquivos", content=em_pedacos())
    assert r.status_code == 413 and "cota" in r.json()["detail"]
    assert arquivos_no_disco() == []


async def test_envios_simultaneos_nao_furam_a_cota(cliente, monkeypatch):
    monkeypatch.setattr(config, "cota_usuario_bytes", 2 * len(PDF))
    await logar(cliente)
    respostas = await asyncio.gather(*(enviar(cliente) for _ in range(4)))
    assert sorted(r.status_code for r in respostas) == [201, 201, 413, 413]
    assert len(arquivos_no_disco()) == 2
    async with SessionLocal() as db:
        assert len((await db.scalars(select(Arquivo))).all()) == 2


async def test_disco_sem_reserva_recusa_envio_sem_ler(cliente, monkeypatch):
    import app.rotas_arquivos as rotas

    await logar(cliente)
    monkeypatch.setattr(rotas.shutil, "disk_usage", lambda _: SimpleNamespace(free=config.reserva_disco_bytes))
    corpo, estado = corpo_vigiado(PDF)
    r = await cliente.post("/arquivos", content=corpo, headers={"Content-Length": str(len(PDF))})
    assert r.status_code == 507 and not estado["lido"]
    assert arquivos_no_disco() == []


async def test_inicializacao_remove_envios_incompletos(banco):
    pasta().mkdir(parents=True, exist_ok=True)
    (pasta() / "abc.parcial").write_bytes(b"%PDF-meio")
    (pasta() / "def.pdf").write_bytes(PDF)
    assert await remover_envios_incompletos() == 1
    assert arquivos_no_disco() == ["def.pdf"]


# --- Consulta e controle de acesso ---


async def test_dono_consulta_e_baixa_o_pdf(cliente):
    await logar(cliente)
    enviado = (await enviar(cliente, nome="Relatório Final.pdf")).json()

    r = await cliente.get(f"/arquivos/{enviado['id']}")
    assert r.status_code == 200 and r.json() == enviado

    r = await cliente.get(f"/arquivos/{enviado['id']}/pdf")
    assert r.status_code == 200 and r.content == PDF
    assert r.headers["content-type"] == "application/pdf"
    assert r.headers["content-disposition"].startswith("inline;")
    assert "Relat%C3%B3rio%20Final.pdf" in r.headers["content-disposition"]
    assert r.headers["x-content-type-options"] == "nosniff"


async def test_outro_usuario_nao_acessa_o_pdf(novo_cliente):
    ana = await logar(novo_cliente(), "ana")
    bruno = await logar(novo_cliente(), "bruno")
    arquivo_id = (await enviar(ana)).json()["id"]

    assert (await bruno.get(f"/arquivos/{arquivo_id}")).status_code == 404
    assert (await bruno.get(f"/arquivos/{arquivo_id}/pdf")).status_code == 404
    assert (await novo_cliente().get(f"/arquivos/{arquivo_id}/pdf")).status_code == 401
    assert (await ana.get(f"/arquivos/{arquivo_id}/pdf")).status_code == 200


async def test_arquivo_inexistente_ou_id_invalido(cliente):
    await logar(cliente)
    assert (await cliente.get(f"/arquivos/{uuid.uuid4()}")).status_code == 404
    assert (await cliente.get("/arquivos/nao-e-uuid")).status_code == 422


# --- Listagem, seleção e exclusão ---


async def test_listagem_e_exclusao_exigem_login(cliente):
    assert (await cliente.get("/arquivos")).status_code == 401
    assert (await cliente.delete(f"/arquivos/{uuid.uuid4()}")).status_code == 401


async def test_listagem_vazia(cliente):
    await logar(cliente)
    resposta = await cliente.get("/arquivos")
    assert resposta.status_code == 200
    assert resposta.json() == {
        "arquivos": [], "total": 0, "usado_bytes": 0, "cota_bytes": config.cota_usuario_bytes,
    }


async def test_listagem_paginada_ordenada_e_restrita_ao_dono(novo_cliente):
    ana = await logar(novo_cliente(), "ana")
    bruno = await logar(novo_cliente(), "bruno")
    assert (await enviar(bruno)).status_code == 201
    ana_id = uuid.UUID((await ana.get("/auth/eu")).json()["id"])
    inicio = datetime(2026, 1, 1, tzinfo=UTC)
    async with SessionLocal() as db:
        db.add_all([
            Arquivo(
                id=uuid.UUID(int=i), usuario_id=ana_id, nome=f"{i}.pdf", tamanho_bytes=i,
                enviado_em=inicio + timedelta(days=(12 - i) // 2),
            )
            for i in range(1, 13)
        ])
        await db.commit()

    paginas = [
        ({}, [2, 1, 4, 3, 6, 5, 8, 7, 10, 9]),
        ({"deslocamento": 10}, [12, 11]),
        ({"deslocamento": 12}, []),
        ({"deslocamento": 2**63 - 1}, []),
    ]
    for params, ids in paginas:
        resposta = await ana.get("/arquivos", params=params)
        assert resposta.status_code == 200
        corpo = resposta.json()
        assert [item["id"] for item in corpo["arquivos"]] == [str(uuid.UUID(int=i)) for i in ids]
        for item, i in zip(corpo["arquivos"], ids):
            assert item["nome"] == f"{i}.pdf" and item["tamanho_bytes"] == i
            assert datetime.fromisoformat(item["enviado_em"]) == inicio + timedelta(days=(12 - i) // 2)
        assert corpo["total"] == 12 and corpo["usado_bytes"] == sum(range(1, 13))
        assert corpo["cota_bytes"] == config.cota_usuario_bytes
    assert (await ana.get("/arquivos", params={"deslocamento": -1})).status_code == 422
    assert (await ana.get("/arquivos", params={"deslocamento": 2**63})).status_code == 422


async def test_exclusao_remove_pdf_e_libera_cota(cliente, monkeypatch):
    monkeypatch.setattr(config, "cota_usuario_bytes", len(PDF))
    await logar(cliente)
    enviado = await enviar(cliente)
    assert enviado.status_code == 201
    arquivo_id = enviado.json()["id"]
    assert (await enviar(cliente)).status_code == 413

    respostas = await asyncio.gather(
        cliente.delete(f"/arquivos/{arquivo_id}"), cliente.delete(f"/arquivos/{arquivo_id}"),
    )
    sucesso, repeticao = sorted(respostas, key=lambda resposta: resposta.status_code)
    assert sucesso.status_code == 204 and sucesso.content == b""
    assert repeticao.status_code == 404
    assert arquivos_no_disco() == []
    async with SessionLocal() as db:
        assert await db.get(Arquivo, uuid.UUID(arquivo_id)) is None
    assert (await cliente.get("/arquivos")).json()["usado_bytes"] == 0
    assert (await enviar(cliente)).status_code == 201


async def test_exclusao_restaura_pdf_se_commit_falhar(cliente, monkeypatch):
    await logar(cliente)
    arquivo_id = (await enviar(cliente)).json()["id"]
    iniciou_recuperacao = asyncio.Event()
    retomar_recuperacao = asyncio.Event()
    reconciliar = rotas_arquivos._reconciliar_exclusao

    async def falhar_commit(self):
        raise RuntimeError("falha simulada no commit")

    async def pausar_recuperacao(db, arquivo_id):
        iniciou_recuperacao.set()
        await retomar_recuperacao.wait()
        await reconciliar(db, arquivo_id)

    with monkeypatch.context() as contexto:
        contexto.setattr(AsyncSession, "commit", falhar_commit)
        contexto.setattr(rotas_arquivos, "_reconciliar_exclusao", pausar_recuperacao)
        exclusao = asyncio.create_task(cliente.delete(f"/arquivos/{arquivo_id}"))
        try:
            await asyncio.wait_for(iniciou_recuperacao.wait(), timeout=5)
            assert arquivos_no_disco() == [f"{arquivo_id}.excluindo"]
            leitura = await asyncio.wait_for(cliente.get(f"/arquivos/{arquivo_id}/pdf"), timeout=5)
            assert leitura.status_code == 200 and leitura.content == PDF
        finally:
            retomar_recuperacao.set()
            with pytest.raises(RuntimeError, match="falha simulada no commit"):
                await exclusao

    assert arquivos_no_disco() == [f"{arquivo_id}.pdf"]
    assert (await cliente.get(f"/arquivos/{arquivo_id}/pdf")).content == PDF
    assert (await cliente.delete(f"/arquivos/{arquivo_id}")).status_code == 204


async def test_exclusao_pendente_e_repetida_pela_limpeza(cliente, monkeypatch):
    await logar(cliente)
    arquivo_id = (await enviar(cliente)).json()["id"]
    pendente = pasta() / f"{arquivo_id}.excluindo"
    unlink = anyio.Path.unlink

    async def falhar_remocao(caminho, *, missing_ok=False):
        if caminho.name == pendente.name:
            raise PermissionError("falha simulada na remoção")
        await unlink(caminho, missing_ok=missing_ok)

    with monkeypatch.context() as contexto:
        contexto.setattr(anyio.Path, "unlink", falhar_remocao)
        resposta = await cliente.delete(f"/arquivos/{arquivo_id}")
    assert resposta.status_code == 202
    assert "pendente" in resposta.json()["detail"]
    assert pendente.read_bytes() == PDF
    assert (await cliente.get(f"/arquivos/{arquivo_id}/pdf")).status_code == 404
    assert (await cliente.get("/arquivos")).json()["usado_bytes"] == 0

    concluiu_limpeza = asyncio.Event()

    async def sinalizar_limpeza():
        await recuperar_exclusoes_incompletas()
        concluiu_limpeza.set()

    monkeypatch.setattr(retencao, "recuperar_exclusoes_incompletas", sinalizar_limpeza)
    limpeza = asyncio.create_task(retencao.laco_limpeza())
    try:
        await asyncio.wait_for(concluiu_limpeza.wait(), timeout=5)
    finally:
        limpeza.cancel()
        with pytest.raises(asyncio.CancelledError):
            await limpeza
    assert arquivos_no_disco() == []


async def test_inicializacao_reconcilia_exclusoes_incompletas(cliente):
    await logar(cliente)
    arquivo_id = (await enviar(cliente)).json()["id"]
    caminho = pasta() / f"{arquivo_id}.pdf"
    caminho.rename(caminho.with_suffix(".excluindo"))
    removido = pasta() / f"{uuid.uuid4()}.excluindo"
    removido.write_bytes(PDF)

    await recuperar_exclusoes_incompletas()

    assert arquivos_no_disco() == [caminho.name]
    assert caminho.read_bytes() == PDF


async def test_outro_usuario_nao_apaga_o_pdf(novo_cliente):
    ana = await logar(novo_cliente(), "ana")
    bruno = await logar(novo_cliente(), "bruno")
    arquivo_id = (await enviar(ana)).json()["id"]

    alheio = await bruno.delete(f"/arquivos/{arquivo_id}")
    inexistente = await bruno.delete(f"/arquivos/{uuid.uuid4()}")
    assert alheio.status_code == inexistente.status_code == 404
    assert alheio.json() == inexistente.json()
    assert (await ana.get(f"/arquivos/{arquivo_id}/pdf")).content == PDF


async def test_selecao_multipla_so_aceita_arquivos_do_dono(novo_cliente):
    ana = await logar(novo_cliente(), "ana")
    bruno = await logar(novo_cliente(), "bruno")
    primeiro = uuid.UUID((await enviar(ana)).json()["id"])
    segundo = uuid.UUID((await enviar(ana)).json()["id"])
    alheio = uuid.UUID((await enviar(bruno)).json()["id"])

    async with SessionLocal() as db:
        usuario = await db.scalar(select(Usuario).where(Usuario.username == "ana"))
        solicitados = [segundo, primeiro, segundo]
        arquivos = await obter_arquivos_do_usuario(db, solicitados, usuario)
        assert [arquivo.id for arquivo in arquivos] == solicitados
        assert await obter_arquivos_do_usuario(db, [], usuario) == []
        for id_invalido in (alheio, uuid.uuid4()):
            with pytest.raises(HTTPException) as erro:
                await obter_arquivos_do_usuario(db, [primeiro, id_invalido, segundo], usuario)
            assert erro.value.status_code == 404

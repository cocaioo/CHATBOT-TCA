import asyncio
import uuid
from pathlib import Path
from types import SimpleNamespace

import pytest
from sqlalchemy import select

from app.config import config
from app.db import SessionLocal
from app.main import app
from app.models import Arquivo
from app.rotas_arquivos import remover_envios_incompletos

PDF = b"%PDF-1.7\n1 0 obj\n<<>>\nendobj\n%%EOF\n"


def pasta() -> Path:
    return Path(config.diretorio_dados) / "pdfs"


def arquivos_no_disco() -> list[str]:
    return sorted(p.name for p in pasta().iterdir()) if pasta().exists() else []


async def logar(cliente, username="ana"):
    r = await cliente.post("/auth/registro", json={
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

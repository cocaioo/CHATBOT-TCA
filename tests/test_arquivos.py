import uuid
from pathlib import Path

import pytest
from sqlalchemy import select

from app.config import config
from app.db import SessionLocal
from app.models import Arquivo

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

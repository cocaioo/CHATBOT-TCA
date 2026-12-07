import asyncio
from datetime import UTC, datetime, timedelta
from types import SimpleNamespace

import pytest
from sqlalchemy import func, select, update
from sqlalchemy.ext.asyncio import AsyncSession

from app import rotas_arquivos, rotas_auth
from app.auth import remover_sessoes_expiradas
from app.config import config
from app.db import SessionLocal
from app.models import SessaoUsuario, Usuario

COOKIE = config.cookie_auth_nome
PNG = b"\x89PNG\r\n\x1a\n" + b"\x00" * 32
JPEG = b"\xff\xd8\xff\xe0" + b"\x00" * 32


def dados(**extra):
    return {
        "nome_completo": "Ana Souza",
        "username": "ana",
        "email": "ana@exemplo.com",
        "senha": "senha-forte-123",
        **extra,
    }


async def registrar(cliente, imagem=None, **extra):
    arquivos = {"imagem": imagem} if imagem is not None else None
    return await cliente.post("/auth/registro", data=dados(**extra), files=arquivos)


def imagens_no_disco() -> list[str]:
    pasta = config.diretorio_dados / "imagens_perfil"
    return sorted(p.name for p in pasta.iterdir()) if pasta.exists() else []


async def contar_sessoes() -> int:
    async with SessionLocal() as db:
        return await db.scalar(select(func.count()).select_from(SessaoUsuario))


# --- Registro ---


async def test_registro_cria_usuario_e_ja_entra_logado(cliente):
    r = await registrar(cliente, descricao="Estudante")
    assert r.status_code == 201
    corpo = r.json()
    assert corpo["nome_completo"] == "Ana Souza" and corpo["username"] == "ana"
    assert corpo["email"] == "ana@exemplo.com" and corpo["descricao"] == "Estudante"
    assert corpo["imagem_perfil_url"] is None and corpo["criado_em"]
    assert "senha" not in corpo and "senha_hash" not in corpo

    set_cookie = r.headers["set-cookie"].lower()
    for atributo in ("httponly", "secure", "samesite=lax", f"max-age={config.sessao_usuario_segundos}"):
        assert atributo in set_cookie
    assert (await cliente.get("/auth/eu")).json() == corpo


async def test_senha_guardada_como_hash_argon2(cliente):
    await registrar(cliente)
    async with SessionLocal() as db:
        usuario = await db.scalar(select(Usuario))
        sessao = await db.scalar(select(SessaoUsuario))
    # Parâmetros da OWASP (19 MiB, 2 iterações, 1 thread), não o padrão de 64 MiB.
    assert usuario.senha_hash.startswith("$argon2id$v=19$m=19456,t=2,p=1$")
    assert "senha-forte-123" not in usuario.senha_hash
    # O banco guarda só o hash do token, nunca o valor do cookie.
    assert sessao.token_hash != cliente.cookies[COOKIE] and len(sessao.token_hash) == 64


async def test_campos_opcionais_podem_faltar(cliente):
    r = await registrar(cliente)
    assert r.status_code == 201 and r.json()["descricao"] is None


async def test_username_e_email_sao_normalizados(cliente):
    r = await registrar(cliente, username="  Ana.Souza ", email="Ana@Exemplo.COM")
    assert r.json()["username"] == "ana.souza" and r.json()["email"] == "ana@exemplo.com"


async def test_username_ou_email_repetido_retorna_409(novo_cliente):
    await registrar(novo_cliente())
    mesmo_username = await registrar(novo_cliente(), username="ANA", email="outra@exemplo.com")
    mesmo_email = await registrar(novo_cliente(), username="outra", email="ANA@exemplo.com")
    assert mesmo_username.status_code == 409 and "username" in mesmo_username.json()["detail"]
    assert mesmo_email.status_code == 409 and "email" in mesmo_email.json()["detail"]


async def test_registro_valida_campos(cliente):
    invalidos = [
        {"senha": "curta"},
        {"email": "nao-e-email"},
        {"username": "a"},
        {"username": "com espaço"},
        {"nome_completo": " "},
        {"descricao": "x" * 501},
    ]
    for campo in invalidos:
        assert (await registrar(cliente, **campo)).status_code == 422, campo
    for obrigatorio in ("nome_completo", "username", "email", "senha"):
        corpo = dados()
        del corpo[obrigatorio]
        assert (await cliente.post("/auth/registro", data=corpo)).status_code == 422, obrigatorio
    assert await contar_sessoes() == 0


# --- Login e logout ---


async def test_login_por_username_e_por_email(novo_cliente):
    await registrar(novo_cliente())
    for login in ("ana", "ANA", "ana@exemplo.com", "Ana@Exemplo.com"):
        cliente = novo_cliente()
        r = await cliente.post("/auth/login", json={"login": login, "senha": "senha-forte-123"})
        assert r.status_code == 200 and r.json()["username"] == "ana", login
        assert (await cliente.get("/auth/eu")).status_code == 200


async def test_login_invalido_nao_revela_o_motivo(novo_cliente):
    await registrar(novo_cliente())
    cliente = novo_cliente()
    senha_errada = await cliente.post("/auth/login", json={"login": "ana", "senha": "errada-123"})
    inexistente = await cliente.post("/auth/login", json={"login": "bruno", "senha": "errada-123"})
    assert senha_errada.status_code == inexistente.status_code == 401
    assert senha_errada.json() == inexistente.json()
    assert COOKIE not in cliente.cookies


async def test_erro_de_validacao_nao_devolve_a_senha(cliente):
    curta = await registrar(cliente, senha="curta12")
    sem_email = await cliente.post("/auth/registro", data={**dados(senha="segredo-123456"), "email": None})
    faltando = await cliente.post("/auth/registro", data={"username": "ana", "senha": "segredo-123456"})
    login = await cliente.post("/auth/login", json={"login": "", "senha": "segredo-123456"})
    for r in (curta, sem_email, faltando, login):
        assert r.status_code == 422
        assert "curta12" not in r.text and "segredo-123456" not in r.text
        assert all("input" not in erro and erro["loc"] for erro in r.json()["detail"])


async def test_novo_login_revoga_a_sessao_anterior_do_navegador(cliente):
    await registrar(cliente)
    anterior = cliente.cookies[COOKIE]
    r = await cliente.post("/auth/login", json={"login": "ana", "senha": "senha-forte-123"})
    assert r.status_code == 200 and cliente.cookies[COOKIE] != anterior
    assert await contar_sessoes() == 1
    cliente.cookies.set(COOKIE, anterior, domain="teste.local")
    assert (await cliente.get("/auth/eu")).status_code == 401


async def test_hashes_de_senha_simultaneos_sao_limitados(novo_cliente, monkeypatch):
    import threading
    import time

    from app import auth

    ativos = maximo = 0
    trava = threading.Lock()
    original = auth._hasher

    class HasherLento:
        def hash(self, senha):
            nonlocal ativos, maximo
            with trava:
                ativos += 1
                maximo = max(maximo, ativos)
            time.sleep(0.05)
            with trava:
                ativos -= 1
            return original.hash(senha)

    monkeypatch.setattr(auth, "_hasher", HasherLento())
    respostas = await asyncio.gather(*(
        registrar(novo_cliente(), username=f"user{i}", email=f"user{i}@exemplo.com") for i in range(8)
    ))
    assert all(r.status_code == 201 for r in respostas)
    assert maximo == config.hash_senha_simultaneos


async def test_rotas_protegidas_exigem_login(cliente):
    assert (await cliente.get("/auth/eu")).status_code == 401
    assert (await cliente.patch("/usuarios/eu", json={"descricao": "x"})).status_code == 401
    assert (await cliente.get("/usuarios/eu/imagem")).status_code == 401
    cliente.cookies.set(COOKIE, "token-inventado", domain="teste.local")
    assert (await cliente.get("/auth/eu")).status_code == 401


async def test_logout_invalida_a_sessao_no_servidor(cliente):
    await registrar(cliente)
    token = cliente.cookies[COOKIE]
    r = await cliente.post("/auth/logout")
    assert r.status_code == 204 and COOKIE not in cliente.cookies
    assert await contar_sessoes() == 0
    # Reapresentar o token antigo não funciona mais.
    cliente.cookies.set(COOKIE, token, domain="teste.local")
    assert (await cliente.get("/auth/eu")).status_code == 401


async def test_sessao_expirada_e_recusada_e_removida(cliente):
    await registrar(cliente)
    async with SessionLocal() as db:
        await db.execute(update(SessaoUsuario).values(expira_em=datetime.now(UTC) - timedelta(seconds=1)))
        await db.commit()
    assert (await cliente.get("/auth/eu")).status_code == 401
    async with SessionLocal() as db:
        assert await remover_sessoes_expiradas(db) == 1
    assert await contar_sessoes() == 0


async def test_usuarios_ficam_isolados(novo_cliente):
    ana, bruno = novo_cliente(), novo_cliente()
    await registrar(ana)
    await registrar(bruno, username="bruno", email="bruno@exemplo.com", nome_completo="Bruno Lima")
    assert (await ana.get("/auth/eu")).json()["username"] == "ana"
    assert (await bruno.get("/auth/eu")).json()["username"] == "bruno"


# --- Perfil ---


async def test_editar_perfil_altera_so_os_campos_enviados(cliente):
    await registrar(cliente, descricao="Antiga")
    r = await cliente.patch("/usuarios/eu", json={"nome_completo": "Ana S. Lima", "email": "NOVO@exemplo.com"})
    assert r.status_code == 200
    assert r.json()["nome_completo"] == "Ana S. Lima" and r.json()["email"] == "novo@exemplo.com"
    assert r.json()["descricao"] == "Antiga" and r.json()["username"] == "ana"

    r = await cliente.patch("/usuarios/eu", json={"descricao": None})
    assert r.json()["descricao"] is None
    assert (await cliente.get("/auth/eu")).json() == r.json()


async def test_editar_perfil_valida_e_respeita_unicidade(novo_cliente):
    ana, bruno = novo_cliente(), novo_cliente()
    await registrar(ana)
    await registrar(bruno, username="bruno", email="bruno@exemplo.com")
    assert (await bruno.patch("/usuarios/eu", json={"username": "ana"})).status_code == 409
    assert (await bruno.patch("/usuarios/eu", json={"email": "ana@exemplo.com"})).status_code == 409
    assert (await bruno.patch("/usuarios/eu", json={"nome_completo": None})).status_code == 422
    # Reenviar o próprio username não é conflito.
    assert (await ana.patch("/usuarios/eu", json={"username": "ana"})).status_code == 200


async def test_trocar_senha_derruba_outras_sessoes(novo_cliente):
    computador, celular = novo_cliente(), novo_cliente()
    await registrar(computador)
    await celular.post("/auth/login", json={"login": "ana", "senha": "senha-forte-123"})

    errada = await computador.put("/usuarios/eu/senha", json={"senha_atual": "errada", "senha_nova": "nova-senha-456"})
    assert errada.status_code == 400

    r = await computador.put("/usuarios/eu/senha", json={"senha_atual": "senha-forte-123", "senha_nova": "nova-senha-456"})
    assert r.status_code == 204
    assert (await computador.get("/auth/eu")).status_code == 200
    assert (await celular.get("/auth/eu")).status_code == 401

    antiga = await celular.post("/auth/login", json={"login": "ana", "senha": "senha-forte-123"})
    nova = await celular.post("/auth/login", json={"login": "ana", "senha": "nova-senha-456"})
    assert antiga.status_code == 401 and nova.status_code == 200


# --- Imagem de perfil ---


async def test_enviar_baixar_e_remover_imagem(cliente):
    await registrar(cliente)
    assert (await cliente.get("/usuarios/eu/imagem")).status_code == 404

    r = await cliente.put("/usuarios/eu/imagem", files={"arquivo": ("../../foto.png", PNG, "image/png")})
    assert r.status_code == 200 and r.json()["imagem_perfil_url"] == "/usuarios/eu/imagem"
    baixada = await cliente.get("/usuarios/eu/imagem")
    assert baixada.status_code == 200 and baixada.content == PNG
    assert baixada.headers["content-type"] == "image/png"

    # Trocar por outro formato substitui o arquivo anterior.
    await cliente.put("/usuarios/eu/imagem", files={"arquivo": ("foto.jpg", JPEG, "image/jpeg")})
    baixada = await cliente.get("/usuarios/eu/imagem")
    assert baixada.content == JPEG and baixada.headers["content-type"] == "image/jpeg"
    usuario_id = (await cliente.get("/auth/eu")).json()["id"]
    [imagem] = imagens_no_disco()
    assert imagem.startswith(usuario_id) and imagem.endswith(".jpg")

    assert (await cliente.delete("/usuarios/eu/imagem")).status_code == 204
    assert (await cliente.get("/auth/eu")).json()["imagem_perfil_url"] is None
    assert (await cliente.get("/usuarios/eu/imagem")).status_code == 404
    assert imagens_no_disco() == []


async def test_troca_de_imagem_que_falha_no_banco_mantem_a_anterior(cliente, monkeypatch):
    await registrar(cliente, imagem=("foto.png", PNG, "image/png"))
    antes = imagens_no_disco()
    commit_original = AsyncSession.commit

    async def commit_que_falha(self):
        if any(isinstance(objeto, Usuario) for objeto in self.dirty):
            raise RuntimeError("banco fora do ar")
        return await commit_original(self)

    monkeypatch.setattr(AsyncSession, "commit", commit_que_falha)
    with pytest.raises(RuntimeError):
        await cliente.put("/usuarios/eu/imagem", files={"arquivo": ("foto.png", PNG + b"nova", "image/png")})
    with pytest.raises(RuntimeError):
        await cliente.delete("/usuarios/eu/imagem")
    monkeypatch.undo()
    # A imagem nova foi apagada e a anterior continua no disco, sem ter sido sobrescrita.
    assert imagens_no_disco() == antes
    assert (await cliente.get("/usuarios/eu/imagem")).content == PNG


async def test_trocas_simultaneas_de_imagem_nao_deixam_arquivos_esquecidos(cliente):
    await registrar(cliente, imagem=("foto.png", PNG, "image/png"))
    respostas = await asyncio.gather(*(
        cliente.put("/usuarios/eu/imagem", files={"arquivo": ("foto.png", PNG + bytes([i]), "image/png")})
        for i in range(4)
    ))
    assert [r.status_code for r in respostas] == [200] * 4
    assert len(imagens_no_disco()) == 1


async def test_imagem_invalida_ou_grande_demais_e_recusada(cliente):
    await registrar(cliente)
    falsa = await cliente.put("/usuarios/eu/imagem", files={"arquivo": ("foto.png", b"<script>", "image/png")})
    assert falsa.status_code == 415
    grande = PNG + b"\x00" * config.imagem_perfil_max_bytes
    assert (await cliente.put("/usuarios/eu/imagem", files={"arquivo": ("foto.png", grande, "image/png")})).status_code == 413
    assert (await cliente.get("/auth/eu")).json()["imagem_perfil_url"] is None


async def test_registro_com_imagem_de_perfil(cliente):
    r = await registrar(cliente, imagem=("../../foto.png", PNG, "image/png"))
    assert r.status_code == 201 and r.json()["imagem_perfil_url"] == "/usuarios/eu/imagem"
    baixada = await cliente.get("/usuarios/eu/imagem")
    assert baixada.status_code == 200 and baixada.content == PNG
    [imagem] = imagens_no_disco()
    assert imagem.startswith(r.json()["id"]) and imagem.endswith(".png")


async def test_registro_sem_imagem_escolhida(cliente):
    # Formulário do navegador sem arquivo escolhido: o campo chega vazio e sem nome.
    r = await registrar(cliente, imagem=("", b"", "application/octet-stream"))
    assert r.status_code == 201 and r.json()["imagem_perfil_url"] is None
    assert imagens_no_disco() == []


async def test_registro_com_imagem_invalida_nao_cria_a_conta(cliente):
    falsa = await registrar(cliente, imagem=("foto.png", b"<script>", "image/png"))
    grande = PNG + b"\x00" * config.imagem_perfil_max_bytes
    grande_demais = await registrar(cliente, imagem=("foto.png", grande, "image/png"))
    assert falsa.status_code == 415 and grande_demais.status_code == 413
    async with SessionLocal() as db:
        assert await db.scalar(select(func.count()).select_from(Usuario)) == 0
    assert COOKIE not in cliente.cookies and imagens_no_disco() == []


async def test_imagem_sem_espaco_em_disco_e_recusada(novo_cliente, monkeypatch):
    ana = novo_cliente()
    await registrar(ana)
    disco_na_reserva = SimpleNamespace(free=config.reserva_disco_bytes)
    monkeypatch.setattr(rotas_arquivos.shutil, "disk_usage", lambda _: disco_na_reserva)

    troca = await ana.put("/usuarios/eu/imagem", files={"arquivo": ("foto.png", PNG, "image/png")})
    assert troca.status_code == 507
    bruno = await registrar(
        novo_cliente(), imagem=("foto.png", PNG, "image/png"), username="bruno", email="bruno@exemplo.com"
    )
    assert bruno.status_code == 507
    async with SessionLocal() as db:
        assert await db.scalar(select(func.count()).select_from(Usuario)) == 1  # só a conta da ana
    assert imagens_no_disco() == []


async def test_registro_enviado_por_outro_site_e_recusado(cliente):
    # Um formulário de outro site, enviado sem o visitante perceber, não pode criar a conta
    # nem logar o visitante nela (CSRF de login).
    for site in ("cross-site", "same-site"):
        r = await cliente.post(
            "/auth/registro", data=dados(), files={"imagem": ("foto.png", PNG, "image/png")},
            headers={"Sec-Fetch-Site": site},
        )
        assert r.status_code == 403
    assert COOKIE not in cliente.cookies and imagens_no_disco() == []
    async with SessionLocal() as db:
        assert await db.scalar(select(func.count()).select_from(Usuario)) == 0

    # O Swagger e telas servidas pela própria aplicação enviam "same-origin".
    r = await cliente.post("/auth/registro", data=dados(), headers={"Sec-Fetch-Site": "same-origin"})
    assert r.status_code == 201


async def test_registro_recusado_no_banco_apaga_a_imagem(novo_cliente, monkeypatch):
    await registrar(novo_cliente())

    async def sem_conferencia(*_args, **_kwargs):
        return None

    # Simula dois cadastros simultâneos: a conferência passa e o banco recusa o username repetido.
    monkeypatch.setattr(rotas_auth, "_conferir_disponibilidade", sem_conferencia)
    repetido = await registrar(novo_cliente(), imagem=("foto.png", PNG, "image/png"))
    assert repetido.status_code == 409
    assert imagens_no_disco() == []


async def test_imagem_de_um_usuario_nao_aparece_para_outro(novo_cliente):
    ana, bruno = novo_cliente(), novo_cliente()
    await registrar(ana)
    await registrar(bruno, username="bruno", email="bruno@exemplo.com")
    await ana.put("/usuarios/eu/imagem", files={"arquivo": ("foto.png", PNG, "image/png")})
    assert (await bruno.get("/usuarios/eu/imagem")).status_code == 404

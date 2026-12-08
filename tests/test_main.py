async def test_inicio_retorna_pagina_inicial(cliente):
    resposta = await cliente.get("/")
    assert resposta.status_code == 200
    assert "text/html" in resposta.headers["content-type"]
    assert "Resumos" in resposta.text


async def test_pagina_inicial_traz_menu_e_pagina_do_resumo(cliente):
    pagina = (await cliente.get("/")).text
    for rota in ('href="#/arquivos"', 'href="#/resumos"', 'href="#/perfil"'):
        assert rota in pagina
    assert 'id="view-summary"' in pagina and 'id="summary-download-btn"' in pagina
    assert "/static/vendor/purify.min.js" in pagina and "/static/dashboard.js" in pagina


async def test_recursos_estaticos_sao_servidos(cliente):
    estilo = await cliente.get("/static/style.css")
    favicon = await cliente.get("/static/favicon.svg")
    assert estilo.status_code == 200 and "text/css" in estilo.headers["content-type"]
    assert favicon.status_code == 200 and "image/svg+xml" in favicon.headers["content-type"]


async def test_recursos_do_dashboard_sao_servidos(cliente):
    script = await cliente.get("/static/dashboard.js")
    estilo = await cliente.get("/static/dashboard.css")
    assert script.status_code == 200 and "javascript" in script.headers["content-type"]
    assert estilo.status_code == 200 and "text/css" in estilo.headers["content-type"]

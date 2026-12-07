async def test_inicio_redireciona_para_o_swagger(cliente):
    resposta = await cliente.get("/")
    assert resposta.status_code == 307
    assert resposta.headers["location"] == "/docs"


async def test_recursos_estaticos_sao_servidos(cliente):
    estilo = await cliente.get("/static/style.css")
    favicon = await cliente.get("/static/favicon.svg")
    assert estilo.status_code == 200 and "text/css" in estilo.headers["content-type"]
    assert favicon.status_code == 200 and "image/svg+xml" in favicon.headers["content-type"]

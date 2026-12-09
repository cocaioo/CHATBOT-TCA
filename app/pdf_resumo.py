"""Resumo em PDF, para download.

O PDF é montado na hora a partir do resumo salvo: não chama o modelo nem grava em disco. A
`fpdf2` é Python puro (sem bibliotecas do sistema). O Markdown do resumo vira HTML com a
biblioteca `markdown`, e o `write_html` da fpdf2 desenha só as tags que conhece.

Usa a Helvetica embutida nos leitores de PDF, com a codificação Windows-1252, que cobre o
português, aspas curvas, travessões e marcadores. Com uma fonte TrueType a geração ficava 8 vezes
mais lenta (cerca de 1 s por resumo longo), pesado para a CPU da t3.micro. Os poucos símbolos
fora dessa codificação viram equivalentes em texto ou "?".

O conteúdo vem do modelo e pode trazer texto injetado do PDF original: HTML bruto e imagens em
Markdown não são interpretados (aparecem como texto), e o carregamento de arquivos locais ou URLs
externas fica bloqueado na `fpdf2`.
"""

import html
import re
from datetime import datetime, timedelta, timezone

import markdown
from fpdf import FPDF
from fpdf.enums import ResourceAccessPolicy

# Horário de Brasília (sem horário de verão desde 2019); evita depender do tzdata no Windows
FUSO = timezone(timedelta(hours=-3))
CODIFICACAO = "windows-1252"
AVISO_PARCIAL = (
    "Resumo parcial: o material era longo e só parte do texto foi resumida (o início e, quando "
    "possível, trechos das seções intermediárias e o final)."
)
NOMES_DETALHAMENTO = {"breve": "Breve", "padrao": "Padrão", "detalhado": "Detalhado"}
_EQUIVALENTES = str.maketrans({
    "≥": ">=", "≤": "<=", "≠": "!=", "≈": "~", "→": "->", "←": "<-", "⇒": "=>",
    "✓": "v", "✔": "v", "✗": "x", "✘": "x", " ": " ", " ": " ", " ": " ",
})
# Títulos com o mesmo tom escuro do texto (o padrão da fpdf2 é vermelho)
_COR_TITULO = "#1f3a5f"


# Qualquer entidade HTML além das estruturais (&lt; &gt; &amp; &quot;) é resolvida e passada por
# _para_a_fonte, para que códigos como &#128512; ou &rarr; não virem caracteres fora da fonte
# quando o parser da fpdf2 desescapar o HTML.
_ENTIDADE_HTML = re.compile(r"&(?!lt;|gt;|amp;|quot;)(?:#\d+|#x[0-9a-fA-F]+|[a-zA-Z][a-zA-Z0-9]*);")


def no_fuso(instante: datetime) -> datetime:
    return instante.astimezone(FUSO) if instante.tzinfo else instante


def _para_a_fonte(texto: str) -> str:
    """Troca os símbolos que a Helvetica não tem por equivalentes em texto (ou "?")."""
    return texto.translate(_EQUIVALENTES).encode(CODIFICACAO, "replace").decode(CODIFICACAO)


def _html_do_markdown(conteudo: str) -> str:
    md = markdown.Markdown(extensions=["sane_lists", "tables", "fenced_code"])
    md.preprocessors.deregister("html_block")
    md.inlinePatterns.deregister("html")
    for padrao in ("image_link", "image_reference", "short_image_ref"):
        if padrao in md.inlinePatterns:
            md.inlinePatterns.deregister(padrao)
    convertido = md.convert(_para_a_fonte(conteudo))
    return _ENTIDADE_HTML.sub(
        lambda m: html.escape(_para_a_fonte(html.unescape(m.group(0)))), convertido
    )


def descricao_opcoes(detalhamento: str, relacionados: bool, integrado: bool) -> str:
    """Ex.: "Detalhamento: Breve · Documentos relacionados"."""
    texto = f"Detalhamento: {NOMES_DETALHAMENTO.get(detalhamento, detalhamento)}"
    if integrado:
        texto += " · Documentos relacionados" if relacionados else " · Documentos independentes"
    return texto


def gerar_pdf(
    conteudo: str,
    origens: list[str],
    criado_em: datetime,
    entrada_truncada: bool,
    *,
    detalhamento: str = "padrao",
    relacionados: bool = False,
) -> bytes:
    from fpdf.fonts import FontFace

    integrado = len(origens) > 1
    titulo = "Resumo integrado" if integrado else "Resumo"
    pdf = FPDF(format="A4")
    pdf.resource_access_policy = ResourceAccessPolicy.NONE
    pdf.core_fonts_encoding = CODIFICACAO
    pdf.set_margins(20, 18, 20)
    pdf.set_auto_page_break(True, margin=18)
    pdf.set_title(titulo)
    pdf.set_creator("CHATBOT-TCA")
    pdf.add_page()

    pdf.set_font("helvetica", "B", 18)
    pdf.cell(0, 10, titulo, new_x="LMARGIN", new_y="NEXT")
    pdf.set_font("helvetica", "", 9.5)
    pdf.set_text_color(90, 90, 90)
    data = no_fuso(criado_em)
    pdf.cell(0, 6, f"Gerado em {data:%d/%m/%Y às %H:%M}", new_x="LMARGIN", new_y="NEXT")
    pdf.cell(0, 6, descricao_opcoes(detalhamento, relacionados, integrado), new_x="LMARGIN", new_y="NEXT")
    rotulo = "Documentos de origem: " if integrado else "Documento de origem: "
    pdf.multi_cell(0, 5.5, _para_a_fonte(rotulo + "; ".join(origens)), new_x="LMARGIN", new_y="NEXT")
    pdf.set_text_color(0, 0, 0)

    if entrada_truncada:
        pdf.ln(2)
        pdf.set_fill_color(255, 243, 205)
        pdf.set_font("helvetica", "B", 9.5)
        pdf.multi_cell(0, 6, AVISO_PARCIAL, fill=True, padding=2, new_x="LMARGIN", new_y="NEXT")

    pdf.ln(3)
    pdf.set_draw_color(200, 200, 200)
    pdf.line(pdf.l_margin, pdf.get_y(), pdf.w - pdf.r_margin, pdf.get_y())
    pdf.ln(4)

    pdf.set_font("helvetica", "", 10.5)
    pdf.write_html(
        _html_do_markdown(conteudo),
        ul_bullet_char="•",  # o marcador padrão da fpdf2 não existe no Windows-1252
        li_prefix_color=_COR_TITULO,
        tag_styles={
            "h1": FontFace(color=_COR_TITULO, emphasis="BOLD", size_pt=15),
            "h2": FontFace(color=_COR_TITULO, emphasis="BOLD", size_pt=13),
            "h3": FontFace(color=_COR_TITULO, emphasis="BOLD", size_pt=11.5),
            "h4": FontFace(color=_COR_TITULO, emphasis="BOLD", size_pt=10.5),
        },
    )
    return bytes(pdf.output())

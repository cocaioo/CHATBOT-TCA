"""Análise prévia do texto extraído de um PDF, sem chamar o modelo.

1. Legibilidade: PDFs com fontes sem tabela de caracteres (comum em diários oficiais) são
   extraídos como códigos ("/g4/g29/g31..."). Resumir isso faz o modelo inventar o conteúdo a
   partir do nome do arquivo, então o PDF é recusado antes.
2. Escopo: tipo provável do documento (jurídicos, relatórios, edital, proposta, artigo
   acadêmico), número de páginas, seções encontradas, período e datas do início, valores e
   percentuais citados, linhas com cara de tabela e um tamanho de resumo proporcional ao
   documento. Orienta o modelo a cobrir o documento inteiro, com a extensão adequada, e a trazer o
   que importa em cada tipo de documento.

Tudo é feito com expressões regulares sobre o texto já extraído: custa milissegundos mesmo nos
maiores textos aceitos. O que vem do documento (títulos, datas, valores) vai para o bloco
<documento> do prompt, tratado como dado; fora dele só entra texto da aplicação.
"""

import re
import unicodedata
from dataclasses import dataclass, field

from .prompts import ORIENTACAO_POR_TIPO

# Proporção mínima das letras do texto que formam palavras (2 letras ou mais). Medido em
# 07/12/2026: texto normal, de relatórios a sentenças e acórdãos, fica acima de 0,97; listas
# curtas como "a) b) c)" ficam perto de 0,6; o PDF do STF com fontes sem mapeamento, em 0,03.
# Dígitos e pontuação não contam, para que planilhas e tabelas de números não sejam recusadas.
LEGIBILIDADE_MINIMA = 0.5

_LETRA = re.compile(r"[^\W\d_]")
_PALAVRA = re.compile(r"[^\W\d_]{2,}")
# Fontes CID sem mapeamento também podem sair como "(cid:12)(cid:34)": sem tratar, "cid" contaria
# como palavra de 3 letras. Trocar cada código por uma letra isolada derruba a proporção, como "/g12".
_CODIGO_CID = re.compile(r"\(cid:\d+\)", re.IGNORECASE)


def texto_legivel(texto: str) -> bool:
    texto = _CODIGO_CID.sub(" x ", texto)
    letras = len(_LETRA.findall(texto))
    if not letras:
        return False
    return sum(len(p) for p in _PALAVRA.findall(texto)) / letras >= LEGIBILIDADE_MINIMA


# --- Tipo de documento ---

PALAVRAS_DO_TITULO = 25
_NORMA = r"(lei|decreto|resolucao|portaria)( complementar)? n\w*"


def _no_titulo(padrao: str, palavras: int = PALAVRAS_DO_TITULO) -> str:
    """Casa `padrao` entre as primeiras palavras do texto normalizado, onde fica o título
    (cabe o timbre de órgão ou empresa antes dele)."""
    return rf"^\W*(?:\S+\s+){{0,{palavras}}}?(?:{padrao})\b"


_TIPOS = (
    # (tipo, padrão procurado no início do documento, padrão procurado no texto todo)
    ("acórdão", r"\bacordao\b|\bacordam\b", None),
    # Nem toda sentença tem o título: muitas começam por "Trata-se de ação..." e decidem com "julgo".
    ("sentença", r"\bsentenca\b|\btrata-se de acao\b|\bacao (de|ordinaria|civil)\b", r"\bjulgo\b"),
    ("decisão judicial", r"\bprocesso n|\bautos\b", r"\bdecido\b|\bdefiro\b|\bindefiro\b|\bdetermino\b"),
    ("termo aditivo de contrato", r"\btermo aditivo\b", None),
    ("contrato", r"\bclausula\b", r"\bcontrat"),
    ("ata de reunião", r"\bata\b", r"\breuniao\b"),
    # Edital, proposta e relatórios só contam pelo título: uma lei ou um contrato costumam citar
    # "edital" ou "relatório" no meio do texto. Uma lei cujo título vem primeiro e cita "edital"
    # na ementa continua lei.
    ("lei ou norma", _no_titulo(_NORMA, 3), r"\bart\. ?1"),
    ("edital", _no_titulo(r"edital"), None),
    ("lei ou norma", _NORMA, r"\bart\. ?1"),
    ("proposta comercial", _no_titulo(r"proposta (comercial|de precos?|tecnica)|orcamento"), None),
    (
        "artigo acadêmico",
        r"\babstract\b|\bpalavras-chave\b|\bpalavras chave\b|\bkeywords\b",
        r"\breferencias\b|\bbibliografia\b",
    ),
    (
        "relatório financeiro ou de vendas",
        _no_titulo(
            r"relatorio (comercial|financeiro|de vendas|de faturamento)|balanco patrimonial"
            r"|demonstrac(ao|oes) (financeira|financeiras|do resultado)|fluxo de caixa"
        ),
        None,
    ),
    (
        "relatório financeiro ou de vendas",
        _no_titulo(r"relatorio|fechamento|boletim|balanco"),
        r"\b(faturamento|receita|vendas|lucro|margem bruta|margem liquida|fluxo de caixa|ticket medio)\b",
    ),
    ("relatório técnico ou gerencial", _no_titulo(r"relatorio|laudo|parecer tecnico"), None),
)


def _normalizar(texto: str) -> str:
    return unicodedata.normalize("NFKD", texto).encode("ascii", "ignore").decode().lower()


# O tipo é decidido pelo início do documento: uma sentença costuma citar acórdãos e contratos
# na fundamentação, e o texto inteiro confundiria a classificação.
INICIO_PARA_TIPO = 3_000


def tipo_provavel(texto: str) -> str | None:
    inicio = _normalizar(texto[:INICIO_PARA_TIPO])
    todo = None  # normalizado só se algum tipo precisar
    for tipo, padrao_inicio, padrao_todo in _TIPOS:
        if not re.search(padrao_inicio, inicio):
            continue
        if padrao_todo is not None:
            todo = todo if todo is not None else _normalizar(texto)
            if not re.search(padrao_todo, todo):
                continue
        return tipo
    return None


# --- Seções ---

MAX_SECOES = 25
_PALAVRAS_SECAO = (
    r"E(?:MENTA|menta)|R(?:ELAT[ÓO]RIO|elat[óo]rio)|F(?:UNDAMENTA[ÇC][ÃA]O|undamenta[çc][ãa]o)|"
    r"D(?:ISPOSITIVO|ispositivo)|V(?:OTO|oto)|A(?:C[ÓO]RD[ÃA]O|c[óo]rd[ãa]o)|"
    r"D(?:ECIS[ÃA]O|ecis[ãa]o)|S(?:ENTEN[ÇC]A|enten[çc]a)|C(?:ONCLUS[ÃA]O|onclus[ãa]o)|"
    r"I(?:NTRODU[ÇC][ÃA]O|ntrodu[çc][ãa]o)|D(?:ELIBERA[ÇC][ÕO]ES|elibera[çc][õo]es)"
)
_TITULO = re.compile(
    r"^\s*("
    r"(?:CL[ÁA]USULA|Cl[áa]usula|CAP[ÍI]TULO|Cap[íi]tulo|SE[ÇC][ÃA]O|Se[çc][ãa]o|T[ÍI]TULO|T[íi]tulo)"
    r"\s+[A-ZÁÉÍÓÚÂÊÔÃÕÇ\d][^\s.:;-]*"  # Cláusula Primeira, Cláusula 1ª, Capítulo II
    r"(?:\s*[-–:]\s*[^.\n]{2,60})?"  # "- DO OBJETO"
    r"|[IVX]{1,5}\s*[-–.)]\s*[^\W\d_][^.\n]{2,50}"  # I - RELATÓRIO
    # Palavra-chave sozinha na linha: "Ementa: ..." no meio de uma citação não é seção
    rf"|(?:{_PALAVRAS_SECAO})(?=\s*:?\s*$)"
    r")",
    re.MULTILINE,
)


# Títulos genéricos, para relatórios, editais, propostas e artigos: "1. Introdução",
# "2.3 - Resultados do trimestre" ou uma linha curta toda em maiúsculas ("RESULTADOS").
_TITULO_NUMERADO = re.compile(r"\d{1,2}(?:\.\d{1,2}){0,3}[.)]?\s*[-–]?\s+[A-ZÁÉÍÓÚÂÊÔÃÕÇ]")
_PALAVRA_LONGA = re.compile(r"[^\W\d_]{4}")
_NUMERO = re.compile(r"\d")
MAX_PALAVRAS_TITULO = 10


def _forma_de_titulo(linha: str) -> str | None:
    """"numerado", "maiusculas" ou None. `linha` já vem sem espaços nas pontas."""
    if not 4 <= len(linha) <= 80 or linha[-1] in ".;:,":
        return None
    palavras = linha.split()
    if len(palavras) > MAX_PALAVRAS_TITULO:
        return None
    if _TITULO_NUMERADO.match(linha):
        # "1 Produto A 10 20" é linha de tabela, não título
        if sum(1 for p in palavras[1:] if _NUMERO.search(p)) <= 1:
            return "numerado"
        return None
    letras = _LETRA.findall(linha)
    if (
        len(linha) <= 70
        and linha.upper() == linha
        and _PALAVRA_LONGA.search(linha)
        and len(letras) >= 0.6 * len(linha.replace(" ", ""))
    ):
        return "maiusculas"
    return None


def _titulos_genericos(texto: str) -> list[tuple[int, str]]:
    linhas: list[tuple[int, str, str | None]] = []  # (posição, linha, forma)
    pos = 0
    for linha in texto.splitlines(keepends=True):
        conteudo = linha.strip()
        if conteudo:
            inicio = pos + len(linha) - len(linha.lstrip())
            linhas.append((inicio, conteudo, _forma_de_titulo(conteudo)))
        pos += len(linha)
    encontrados = []
    for i, (inicio, conteudo, forma) in enumerate(linhas):
        if forma is None:
            continue
        # Linhas vizinhas da mesma forma são lista, sumário ou timbre ("PREFEITURA...\nSECRETARIA..."),
        # não títulos de seção.
        vizinhas = (linhas[j][2] for j in (i - 1, i + 1) if 0 <= j < len(linhas))
        if forma in vizinhas:
            continue
        encontrados.append((inicio, " ".join(conteudo.split())))
    return encontrados


def _titulos_juridicos(texto: str) -> list[tuple[int, str]]:
    return [(m.start(1), " ".join(m.group(1).split()).rstrip(" -–:")) for m in _TITULO.finditer(texto)]


def _sem_estrutura_juridica(juridicos: list[tuple[int, str]]) -> bool:
    """Os títulos genéricos só entram quando o texto não tem a estrutura jurídica (menos de 2
    seções distintas): em sentenças e contratos as linhas em maiúsculas são partes, nomes e
    cabeçalhos, não seções."""
    return len({t.upper() for _, t in juridicos}) < 2


def usa_titulos_genericos(texto: str) -> bool:
    return _sem_estrutura_juridica(_titulos_juridicos(texto))


def titulos(texto: str, genericos: bool | None = None) -> list[tuple[int, str]]:
    """(posição, título) na ordem do texto, com repetições. `genericos=None` decide pelo texto."""
    juridicos = _titulos_juridicos(texto)
    if genericos is None:
        genericos = _sem_estrutura_juridica(juridicos)
    if not genericos:
        return juridicos
    posicoes = {p for p, _ in juridicos}
    return sorted(juridicos + [t for t in _titulos_genericos(texto) if t[0] not in posicoes])


def secoes(texto: str, genericos: bool | None = None) -> list[str]:
    """Títulos de seção, na ordem do documento, sem repetição (cabeçalhos de página se repetem).
    Para um trecho, passe `genericos` decidido pelo documento inteiro (`Analise.titulos_genericos`):
    um trecho de sentença sem títulos jurídicos não deve listar nomes em maiúsculas como seções."""
    encontradas: list[str] = []
    vistas: set[str] = set()
    for _, titulo in titulos(texto, genericos):
        if titulo.upper() not in vistas:
            vistas.add(titulo.upper())
            encontradas.append(titulo)
        if len(encontradas) == MAX_SECOES:
            break
    return encontradas


# --- Período, valores e tabelas ---

_MESES = r"janeiro|fevereiro|mar[çc]o|abril|maio|junho|julho|agosto|setembro|outubro|novembro|dezembro"
_MESES_ABREV = r"jan|fev|mar|abr|mai|jun|jul|ago|set|out|nov|dez"
_ORDINAIS = r"\d{1,2}\s?[ºª°o]?|primeiro|segundo|terceiro|quarto|primeira|segunda"
_PERIODO = re.compile(
    rf"(?<!\w)(?:"
    rf"(?:\d{{1,2}}º?\s+de\s+)?(?:{_MESES})\s*(?:de|/|-)\s*\d{{4}}"  # 15 de março de 2026, jan/2026
    rf"|(?:{_MESES_ABREV})[./-]\d{{2}}(?:\d{{2}})?(?!\d)"  # jan/26, jan/2026
    rf"|(?:{_ORDINAIS})\s+(?:trimestre|semestre|bimestre|quadrimestre)(?:\s*(?:de|/|-)?\s*\d{{4}})?"
    rf"|(?:exerc[íi]cio|ano)(?:\s+de)?\s+\d{{4}}"
    rf"|\d{{1,2}}/\d{{1,2}}/\d{{4}}"
    rf")(?!\w)",
    re.IGNORECASE,
)
MAX_PERIODOS = 4


def periodos(texto: str) -> list[str]:
    """Datas e períodos do início do documento (onde ficam o título e o período coberto)."""
    encontrados: list[str] = []
    vistos: set[str] = set()
    for m in _PERIODO.finditer(texto[:INICIO_PARA_TIPO]):
        periodo = " ".join(m.group().split())
        if periodo.lower() not in vistos:
            vistos.add(periodo.lower())
            encontrados.append(periodo)
            if len(encontrados) == MAX_PERIODOS:
                break
    return encontrados


_VALOR = re.compile(
    r"(?:R\$|US\$|U\$|€|£)\s?-?\d(?:[\d.,]*\d)?"
    r"(?:\s?(?:mil|milh(?:ão|ões|ao|oes)|bilh(?:ão|ões|ao|oes)|bi|mi)(?!\w))?"
    r"|(?<![\w.,])[-+−]?\d+(?:[.,]\d+)?\s?%",
    re.IGNORECASE,
)
MAX_VALORES = 12


def valores(texto: str) -> tuple[list[str], int]:
    """Valores em dinheiro e percentuais distintos, na ordem em que aparecem: os primeiros
    `MAX_VALORES` e o total. Lembram o modelo dos números que o resumo precisa trazer."""
    distintos: dict[str, None] = {}
    for m in _VALOR.finditer(texto):
        distintos.setdefault(" ".join(m.group().split()), None)
    return list(distintos)[:MAX_VALORES], len(distintos)


_TOKEN_NUMERICO = re.compile(r"^[-+(−]?(?:R\$)?\d[\d.,/]*%?\)?$")
MIN_LINHAS_TABELA = 3


def linhas_de_tabela(texto: str) -> int:
    """Linhas com 3 ou mais números que são ao menos 40% da linha: é assim que tabelas e
    planilhas saem na extração de texto."""
    total = 0
    for linha in texto.splitlines():
        if len(linha) > 200:
            continue
        tokens = linha.split()
        numericos = sum(1 for t in tokens if _TOKEN_NUMERICO.match(t))
        if numericos >= 3 and numericos >= 0.4 * len(tokens):
            total += 1
    return total


# --- Tamanho do resumo ---

# (até quantos caracteres de documento, palavras mínimas e máximas do resumo)
_FAIXAS = ((4_000, 150, 300), (20_000, 300, 500), (60_000, 500, 800))
_MAIOR_FAIXA = (800, 1200)


def palavras_do_resumo(caracteres: int) -> tuple[int, int]:
    for limite, minimo, maximo in _FAIXAS:
        if caracteres <= limite:
            return minimo, maximo
    return _MAIOR_FAIXA


@dataclass(frozen=True)
class Analise:
    tipo: str | None
    paginas: int
    caracteres: int
    secoes: list[str]
    truncado: bool = False
    modo_corte: str = "nenhum"  # "nenhum", "inicio" ou "janela"
    periodos: list[str] = field(default_factory=list)
    valores: list[str] = field(default_factory=list)
    total_valores: int = 0
    linhas_tabela: int = 0
    titulos_genericos: bool = True  # o documento não tem estrutura jurídica de seções

    @property
    def tem_tabelas(self) -> bool:
        return self.linhas_tabela >= MIN_LINHAS_TABELA

    @property
    def orientacao(self) -> str | None:
        return ORIENTACAO_POR_TIPO.get(self.tipo) if self.tipo else None

    def descricao(self) -> str:
        """Linhas para o bloco do documento no prompt. Títulos, datas e valores vêm do próprio
        documento: ficam dentro do bloco, tratados como dado, como o resto do texto."""
        if self.truncado and self.modo_corte == "janela":
            tamanho = (
                f"Páginas do arquivo: {self.paginas}; caracteres enviados "
                f"(início, seções-chave e final; páginas intermediárias omitidas): {self.caracteres}"
            )
            rotulo_secoes = "Seções encontradas nos trechos enviados: "
        elif self.truncado:
            tamanho = (
                f"Páginas do arquivo: {self.paginas}; caracteres enviados "
                f"(só o início, texto cortado): {self.caracteres}"
            )
            rotulo_secoes = "Seções encontradas no trecho enviado: "
        else:
            tamanho = f"Páginas: {self.paginas}; caracteres de texto: {self.caracteres}"
            rotulo_secoes = "Seções encontradas: "
        linhas = [f"Tipo provável: {self.tipo or 'não identificado'}", tamanho]
        if self.secoes:
            linhas.append(rotulo_secoes + " | ".join(self.secoes))
        if self.periodos:
            linhas.append("Período ou datas no início do documento: " + "; ".join(self.periodos))
        if self.valores:
            if self.total_valores > len(self.valores):
                rotulo = (
                    f"Valores e percentuais no texto ({len(self.valores)} de {self.total_valores},"
                    " na ordem em que aparecem): "
                )
            else:
                rotulo = "Valores e percentuais no texto: "
            linhas.append(rotulo + "; ".join(self.valores))
        if self.tem_tabelas:
            linhas.append(f"Linhas com aparência de tabela: {self.linhas_tabela}")
        return "\n".join(linhas)


def analisar(
    texto: str, paginas: int, *, truncado: bool = False, modo_corte: str = "nenhum"
) -> Analise:
    corte = modo_corte if modo_corte != "nenhum" else ("inicio" if truncado else "nenhum")
    lista_valores, total_valores = valores(texto)
    genericos = usa_titulos_genericos(texto)
    return Analise(
        tipo=tipo_provavel(texto), paginas=paginas, caracteres=len(texto),
        secoes=secoes(texto, genericos), truncado=truncado, modo_corte=corte,
        periodos=periodos(texto), valores=lista_valores, total_valores=total_valores,
        linhas_tabela=linhas_de_tabela(texto), titulos_genericos=genericos,
    )

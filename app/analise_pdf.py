"""Análise prévia do texto extraído de um PDF, sem chamar o modelo.

1. Legibilidade: PDFs com fontes sem tabela de caracteres (comum em diários oficiais) são
   extraídos como códigos ("/g4/g29/g31..."). Resumir isso faz o modelo inventar o conteúdo a
   partir do nome do arquivo, então o PDF é recusado antes.
2. Escopo: tipo provável do documento, número de páginas, seções encontradas e um tamanho de
   resumo proporcional ao documento. Orienta o modelo a cobrir o documento inteiro, com a
   extensão adequada, e a trazer o que importa em cada tipo de documento.
"""

import re
import unicodedata
from dataclasses import dataclass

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

_TIPOS = (
    # (tipo, padrão procurado no início do documento, padrão procurado no texto todo)
    ("acórdão", r"\bacordao\b|\bacordam\b", None),
    # Nem toda sentença tem o título: muitas começam por "Trata-se de ação..." e decidem com "julgo".
    ("sentença", r"\bsentenca\b|\btrata-se de acao\b|\bacao (de|ordinaria|civil)\b", r"\bjulgo\b"),
    ("decisão judicial", r"\bprocesso n|\bautos\b", r"\bdecido\b|\bdefiro\b|\bindefiro\b|\bdetermino\b"),
    ("termo aditivo de contrato", r"\btermo aditivo\b", None),
    ("contrato", r"\bclausula\b", r"\bcontrat"),
    ("ata de reunião", r"\bata\b", r"\breuniao\b"),
    ("lei ou norma", r"\b(lei|decreto|resolucao|portaria) n", r"\bart\. ?1"),
)

# O que um bom resumo de cada tipo precisa trazer. Texto da aplicação (nunca do documento).
_ORIENTACAO = {
    "acórdão": (
        "o número do processo e o órgão julgador, as partes e seus papéis (apelante e apelado, ou "
        "equivalentes), o que decidiu a instância "
        "anterior, o que o tribunal decidiu e o que mudou, os principais fundamentos (incluindo os "
        "artigos de lei citados no texto), os valores fixados, custas e honorários, e quem "
        "participou do julgamento"
    ),
    "sentença": (
        "o número do processo e o juízo, as partes e seus papéis (autor e réu), o que foi pedido, "
        "as teses da defesa e se foram acolhidas, a decisão sobre cada pedido "
        "(procedente, improcedente ou em parte), os valores concedidos separados dos valores "
        "pedidos, os principais fundamentos (incluindo os artigos de lei citados no texto), "
        "correção, juros, custas e honorários"
    ),
    "decisão judicial": (
        "o número do processo e o juízo, as partes e seus papéis, o que foi requerido, o que foi "
        "decidido e por quê, prazos e "
        "providências determinadas"
    ),
    "termo aditivo de contrato": (
        "as partes, o contrato alterado, cada cláusula que muda (o valor antigo e o novo exatamente "
        "como escritos nos documentos, sem calcular a diferença), o que permanece igual e a partir "
        "de quando vale"
    ),
    "contrato": (
        "as partes, o objeto, o prazo, os valores e a forma de pagamento, o reajuste, as "
        "garantias, as multas, as condições de rescisão e as principais obrigações de cada parte"
    ),
    "ata de reunião": (
        "quem participou e quem presidiu, cada deliberação e seu resultado, os valores, os "
        "responsáveis e os prazos"
    ),
    "lei ou norma": (
        "o objetivo da norma, a quem se aplica, as principais regras, obrigações e proibições, "
        "as sanções e os prazos de vigência"
    ),
}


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


def secoes(texto: str) -> list[str]:
    """Títulos de seção, na ordem do documento, sem repetição (cabeçalhos de página se repetem)."""
    encontradas: list[str] = []
    for m in _TITULO.finditer(texto):
        titulo = " ".join(m.group(1).split()).rstrip(" -–:")
        if titulo.upper() not in (t.upper() for t in encontradas):
            encontradas.append(titulo)
        if len(encontradas) == MAX_SECOES:
            break
    return encontradas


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

    @property
    def orientacao(self) -> str | None:
        return _ORIENTACAO.get(self.tipo) if self.tipo else None

    def descricao(self) -> str:
        """Linhas para o bloco do documento no prompt. Os títulos vêm do próprio documento:
        ficam dentro do bloco, tratados como dado, como o resto do texto."""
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
        return "\n".join(linhas)


def analisar(
    texto: str, paginas: int, *, truncado: bool = False, modo_corte: str = "nenhum"
) -> Analise:
    corte = modo_corte if modo_corte != "nenhum" else ("inicio" if truncado else "nenhum")
    return Analise(
        tipo=tipo_provavel(texto), paginas=paginas, caracteres=len(texto),
        secoes=secoes(texto), truncado=truncado, modo_corte=corte,
    )

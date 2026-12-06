"""Coleta e cálculo do custo dos senadores (Senado Federal — dados abertos).

CEAPS (cota para o exercício da atividade parlamentar dos senadores):
  despesa_ceaps_AAAA.csv — latin-1, ";" — a primeira linha costuma ser
  "ULTIMA ATUALIZACAO";"dd/mm/aaaa"; o cabeçalho vem depois. Valores com vírgula.
"""
import csv
import hashlib
import io
import re
import unicodedata
from datetime import date

import config
from coletor.privacidade import cpf_valido, mascarar_cpf_no_texto


def norm(s: str) -> str:
    s = unicodedata.normalize("NFKD", s or "").encode("ascii", "ignore").decode().upper()
    return re.sub(r"\s+", " ", re.sub(r"[^A-Z ]", " ", s)).strip()


def br_float(v) -> float:
    s = str(v or "").strip().replace("R$", "").replace(" ", "")
    if not s:
        return 0.0
    if "," in s:
        s = s.replace(".", "").replace(",", ".")
    try:
        return float(s)
    except ValueError:
        return 0.0


def _dig(s) -> str:
    return re.sub(r"\D", "", str(s or ""))


_VALOR_BR = re.compile(r"\d{1,3}(?:\.\d{3})*,\d{2}|\d+,\d{2}")


def _parece_valor(v) -> bool:
    """A planilha do Senado sempre grava o valor com centavos ("460,45"). Um inteiro cru
    ("2016557") não é um valor — é sinal de que a coluna escorregou (linha quebrada)."""
    s = str(v or "").strip().replace("R$", "").replace(" ", "")
    return bool(s) and bool(_VALOR_BR.fullmatch(s))


def chave_e_doc(doc_bruto: str, nome: str) -> tuple[str, str, str]:
    """(chave interna, documento para exibir, PJ/PF/—). CPF nunca é guardado inteiro."""
    d = _dig(doc_bruto)
    if len(d) == 14:
        return d, f"{d[:2]}.{d[2:5]}.{d[5:8]}/{d[8:12]}-{d[12:]}", "PJ"
    if len(d) == 11:
        # a chave NÃO usa o CPF inteiro (um resumo do CPF pode ser revertido testando ~1.000
        # combinações, já que os 6 dígitos do meio são públicos): usa só o que já é público.
        return "pf" + hashlib.sha1(f"{d[3:9]}|{norm(nome)}".encode()).hexdigest()[:12], f"***.{d[3:6]}.{d[6:9]}-**", "PF"
    base = re.sub(r"[^a-z0-9]+", "-", str(nome).lower()).strip("-")[:24] or "sem-nome"
    return "sd-" + base, "", "—"


def _data(s: str) -> str:
    s = (s or "").strip()
    m = re.match(r"(\d{2})/(\d{2})/(\d{4})", s)
    if m:
        return f"{m.group(3)}-{m.group(2)}-{m.group(1)}"
    m = re.match(r"(\d{4})-(\d{2})-(\d{2})", s)
    return m.group(0) if m else ""


def ler_ceaps(conteudo: bytes) -> list[dict]:
    """Linhas normalizadas: ano, mes, senador, tipo, doc, chave, tipo_doc, fornecedor, documento, data, detalhe, valor, cod."""
    for enc in ("utf-8-sig", "latin-1"):
        try:
            txt = conteudo.decode(enc)
            break
        except UnicodeDecodeError:
            continue
    linhas = txt.splitlines()
    ini = next((i for i, l in enumerate(linhas[:10]) if "SENADOR" in l.upper() and "VALOR" in l.upper()), None)
    if ini is None:
        raise ValueError("cabeçalho da CEAPS não encontrado")
    leitor = csv.DictReader(io.StringIO("\n".join(linhas[ini:])), delimiter=";")
    out = []
    for r in leitor:
        r = {norm(k).replace(" ", "_"): (v or "").strip() for k, v in r.items() if k}
        sen = r.get("SENADOR", "")
        if not sen:
            continue
        v_bruto = r.get("VALOR_REEMBOLSADO") or r.get("VALOR")
        doc_bruto = r.get("DOCUMENTO", "")
        data_bruta = r.get("DATA", "")
        det_bruto = r.get("DETALHAMENTO", "")
        # Conserto de linha quebrada da planilha: às vezes um campo de texto vem com aspas
        # malformadas (ex.: 'SEM FATURA"') e o leitor CSV funde DOCUMENTO+DATA numa coluna só,
        # empurrando as demais uma casa para a esquerda — o COD_DOCUMENTO (um inteiro grande) cai
        # no lugar do VALOR e o valor real (ex.: "460,45") cai no DETALHAMENTO. Desfaz o deslize.
        if not _parece_valor(v_bruto) and _parece_valor(det_bruto):
            v_bruto = det_bruto
            m = re.search(r"\d{2}/\d{2}/\d{4}", doc_bruto)
            if m and not _data(data_bruta):
                data_bruta = m.group(0)
            doc_bruto = re.split(r'["\s;]*\d{2}/\d{2}/\d{4}.*$', doc_bruto)[0].strip().strip('"').strip()
            # o detalhamento verdadeiro, se havia, escorregou para a coluna da data
            det_bruto = data_bruta if (data_bruta and not _data(data_bruta)) else ""
        valor = br_float(v_bruto)
        forn = mascarar_cpf_no_texto(re.sub(r"\s+", " ", r.get("FORNECEDOR", "")).strip())
        chave, doc, td = chave_e_doc(r.get("CNPJ_CPF", ""), forn)
        out.append({
            "ano": int(_dig(r.get("ANO")) or 0), "mes": int(_dig(r.get("MES")) or 0), "senador": sen, "senador_norm": norm(sen),
            "tipo": re.sub(r"\s+", " ", r.get("TIPO_DESPESA", "")).strip(), "chave": chave, "doc": doc, "tipo_doc": td,
            "fornecedor": forn, "documento": numero_documento(doc_bruto)[:40], "data": _data(data_bruta),
            "detalhe": mascarar_cpf_no_texto(re.sub(r"\s+", " ", det_bruto).strip()[:600]), "valor": round(valor, 2),
            "cod": r.get("COD_DOCUMENTO", ""), "passageiros": passageiros(det_bruto),
        })
    return out


# Nomes curtos para os tipos de despesa da CEAPS (o texto oficial é longo)
TIPOS_CURTOS = [
    ("aluguel de imove", "Aluguel de imóveis e despesas do escritório"),
    ("aquisicao de material de consumo", "Material de consumo do escritório"),
    ("contratacao de consultorias", "Consultorias, assessorias e pesquisas"),
    ("divulgacao", "Divulgação da atividade parlamentar"),
    ("locomocao", "Locomoção, hospedagem, alimentação e combustíveis"),
    ("passagens aereas", "Passagens aéreas, aquáticas e terrestres"),
    ("seguranca", "Serviços de segurança privada"),
]


def numero_documento(s: str) -> str:
    """Nº do documento da nota. Em aluguéis pagos a pessoa física, às vezes vem o CPF do dono do imóvel:
    CPF com pontuação, ou 11 dígitos que formam um CPF válido, sai mascarado."""
    s = mascarar_cpf_no_texto((s or "").strip())
    d = re.sub(r"\D", "", s)
    if len(d) == 11 and d == s.replace(".", "").replace("-", "").strip() and cpf_valido(d):
        return f"***.{d[3:6]}.{d[6:9]}-**"
    return s


def tipo_curto(t: str) -> str:
    n = norm(t).lower()
    for chave, nome in TIPOS_CURTOS:
        if chave in n:
            return nome
    return t or "Outros"


# ------------------------------------------------------------- senadores
def _lista(obj, *caminho):
    for c in caminho:
        if isinstance(obj, dict):
            obj = obj.get(c)
        else:
            return []
    if obj is None:
        return []
    return obj if isinstance(obj, list) else [obj]


def _uf_dos_mandatos(p: dict, leg: int | None = None) -> str:
    """UF do mandato (as listas por legislatura antigas só trazem a UF dentro de Mandatos/Mandato)."""
    ufs = []
    for m in _lista(p, "Mandatos", "Mandato"):
        uf = (m.get("UfParlamentar") or "").strip()
        if not uf:
            continue
        legs = set()
        for k in ("PrimeiraLegislaturaDoMandato", "SegundaLegislaturaDoMandato"):
            n = str((m.get(k) or {}).get("NumeroLegislatura") or "").strip()
            if n.isdigit():
                legs.add(int(n))
        ufs.append((leg in legs if leg else False, uf))
    ufs.sort(key=lambda x: not x[0])
    return ufs[0][1] if ufs else ""


def ler_lista_senadores(js: dict, leg: int | None = None) -> list[dict]:
    """Aceita a lista atual e a lista por legislatura da API do Senado."""
    parl = (_lista(js, "ListaParlamentarLegislatura", "Parlamentares", "Parlamentar")
            or _lista(js, "ListaParlamentarEmExercicio", "Parlamentares", "Parlamentar"))
    out = []
    for p in parl:
        i = p.get("IdentificacaoParlamentar") or {}
        cod = str(i.get("CodigoParlamentar") or "").strip()
        if not cod.isdigit():
            continue
        out.append({"id": int(cod), "nome": i.get("NomeParlamentar") or "", "nome_completo": i.get("NomeCompletoParlamentar") or "",
                    "partido": i.get("SiglaPartidoParlamentar") or "", "uf": i.get("UfParlamentar") or _uf_dos_mandatos(p, leg),
                    "sexo": i.get("SexoParlamentar") or "", "foto": i.get("UrlFotoParlamentar") or ""})
    return out


def ler_exercicios(js: dict) -> list[tuple[str, str]]:
    """Períodos em exercício [(início, fim ou "")] a partir de /senador/{id}/mandatos."""
    out = []
    for m in _lista(js, "MandatoParlamentar", "Parlamentar", "Mandatos", "Mandato"):
        for e in _lista(m, "Exercicios", "Exercicio"):
            ini = (e.get("DataInicio") or "")[:10]
            if ini:
                out.append((ini, (e.get("DataFim") or "")[:10]))
    return sorted(set(out))


def ler_uf_mandatos(js: dict) -> str:
    """UF do mandato mais recente a partir de /senador/{id}/mandatos."""
    p = (js.get("MandatoParlamentar") or {}).get("Parlamentar") or {}
    ms = _lista(p, "Mandatos", "Mandato")
    ms = sorted(ms, key=lambda m: str((m.get("PrimeiraLegislaturaDoMandato") or {}).get("NumeroLegislatura") or ""), reverse=True)
    return next(((m.get("UfParlamentar") or "").strip() for m in ms if (m.get("UfParlamentar") or "").strip()), "")


def meses_em_exercicio(exercicios: list[tuple[str, str]], ano: int, ultimo_mes: int) -> list[int]:
    meses = set()
    for ini, fim in exercicios:
        a_ini = date.fromisoformat(ini)
        a_fim = date.fromisoformat(fim) if fim else date(9999, 12, 31)
        for m in range(1, ultimo_mes + 1):
            p, u = date(ano, m, 1), date(ano, m, 28)
            if a_ini <= u and a_fim >= p:
                meses.add(m)
    return sorted(meses)


PALAVRAS_VAZIAS = {"DE", "DA", "DO", "DAS", "DOS", "E", "DR", "DRA", "SENADOR", "SENADORA"}


def _palavras(n: str) -> set[str]:
    return {w for w in norm(n).split() if w not in PALAVRAS_VAZIAS and len(w) > 1}


def casar_nomes(ceaps_nomes: set[str], senadores: list[dict], todos: list[dict] | None = None,
                apelidos: dict[str, int] | None = None) -> dict[str, int]:
    """Nome que aparece na CEAPS -> código do senador. Só casa quando não há ambiguidade.

    1. tabela manual de apelidos (config.APELIDOS_CEAPS);
    2. nome parlamentar ou completo idêntico (sem acento);
    3. todas as palavras do nome da CEAPS aparecem no nome completo (ou parlamentar) de um único senador
       — "WEVERTON ROCHA" -> "Weverton Rocha Marques de Sousa"; "EDUARDO SILVA" não casa com "Eduardo Braga".
    Os passos 2 e 3 olham primeiro os senadores das legislaturas do ano e, se nada casar,
    todos os senadores já vistos (suplentes que assumiram fora da lista da legislatura).
    """
    apelidos = {norm(k): v for k, v in (apelidos or {}).items()}

    def tentar(n: str, pool: list[dict]):
        exato = {s["id"] for s in pool for x in (s.get("nome"), s.get("nome_completo")) if x and norm(x) == n}
        if len(exato) == 1:
            return next(iter(exato))
        if exato:
            return None
        ws = _palavras(n)
        if len(ws) < 2:
            return None
        cont = {s["id"] for s in pool for x in (s.get("nome_completo"), s.get("nome")) if x and ws <= _palavras(x)}
        return next(iter(cont)) if len(cont) == 1 else None

    out = {}
    for n in ceaps_nomes:
        if n in apelidos:
            out[n] = apelidos[n]
            continue
        sid = tentar(n, senadores)
        if sid is None and todos:
            sid = tentar(n, todos)
        if sid is not None:
            out[n] = sid
    return out


# ------------------------------------------------------------- passageiros
_PASSAGEIRO = re.compile(r"([A-ZÀ-Ý][A-ZÀ-Ý'´`.\- ]+?)\s*\(\s*Matr[íi]cula\s*\d*\s*,\s*([^)]+?)\s*\)", re.I)


def passageiros(detalhe: str) -> list[tuple[str, str]]:
    """[(nome, vínculo)] citados no detalhamento das passagens ("Passageiros: FULANO (Matrícula 123, COMISSIONADO)")."""
    txt = detalhe or ""
    i = txt.upper().find("PASSAGEIRO")
    if i < 0:
        return []
    txt = txt[i:]
    txt = txt[txt.find(":") + 1:] if ":" in txt[:15] else txt[len("PASSAGEIROS"):]
    out = []
    for m in _PASSAGEIRO.finditer(txt):
        nome = re.sub(r"\s+", " ", m.group(1)).strip(" ,;.-")
        nome = re.sub(r"^(E|,)\s+", "", nome)
        if nome:
            out.append((nome.upper(), m.group(2).strip().upper()))
    return out


# ------------------------------------------------------------- custo
def custo(ano: int, meses: list[int], ceaps_total: float, ano_fechado: bool) -> dict:
    """Salário (subsídio × meses em exercício + 13º proporcional em ano fechado) + CEAPS."""
    subs = [config.valor_vigente(config.SUBSIDIO, date(ano, m, 1)) for m in meses]
    salario = sum(subs)
    decimo = (subs[-1] * len(meses) / 12) if (subs and ano_fechado) else 0.0
    return {"salario": round(salario + decimo, 2), "ceaps": round(ceaps_total, 2),
            "total": round(salario + decimo + ceaps_total, 2)}


# ------------------------------------------------------------- previsão até dezembro
def ativo_no_fim(exercicios: list[tuple[str, str]], ano: int, hoje: date) -> bool:
    """Está em exercício agora e sem data de saída antes do fim do ano."""
    for ini, fim in exercicios:
        if ini <= hoje.isoformat() and (not fim or fim >= f"{ano}-12-31"):
            return True
    return False


def prever(ano: int, ult: int, meses: list[int], mensal_ceaps: list[float], ativo: bool) -> dict:
    """Quanto o senador ainda deve custar até 31/12.
    Salário: subsídio × meses que faltam + 13º do ano (pago em dezembro), se continua no cargo.
    Cota: ritmo médio mensal dos meses fechados (o último mês publicado costuma vir incompleto),
    descontando o que já foi gasto. É estimativa."""
    if not ativo or ult >= 12:
        return {"ativo": False, "restante": 0.0, "salario": 0.0, "ceaps": 0.0}
    faltam = list(range(ult + 1, 13))
    subs = [config.valor_vigente(config.SUBSIDIO, date(ano, m, 1)) for m in faltam]
    n_meses = len(meses) + len(faltam)
    decimo = (subs[-1] if subs else 0.0) * n_meses / 12
    base = [v for i, v in enumerate(mensal_ceaps[:ult]) if (i + 1) in meses]
    fechados = base[:-1] if len(base) > 1 else base
    ritmo = sum(fechados) / len(fechados) if fechados else 0.0
    ceaps_rest = max(0.0, ritmo * (len(meses) + len(faltam)) - sum(base))
    sal = sum(subs) + decimo
    return {"ativo": True, "restante": round(sal + ceaps_rest, 2), "salario": round(sal, 2), "ceaps": round(ceaps_rest, 2),
            "ritmo_ceaps": round(ritmo, 2)}

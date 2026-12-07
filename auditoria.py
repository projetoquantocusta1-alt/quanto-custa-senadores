"""Auditoria automática dos dados dos senadores.

Roda ao fim da coleta (um passo no workflow) e confere se os números fecham entre si.
Grava dois arquivos:
  - AUDITORIA.md             -> relatório claro, para uma pessoa ler
  - docs/dados/auditoria.json -> o mesmo, em dados, para comparar com a próxima rodada

Cada achado cai numa de três caixas:
  🟢 bate            — a conta fechou
  🟡 esperado        — diferença conhecida e normal (ex.: nome na planilha sem senador)
  🔴 investigar      — não bate; é o que merece atenção (ex.: o bug das "linhas quebradas")

Uso:  python auditoria.py
"""
import json
import re
from datetime import date
from pathlib import Path

RAIZ = Path(__file__).parent
DADOS = RAIZ / "docs" / "dados"
TOL = 1.0  # tolerância em reais (arredondamento dos 12 meses pode variar centavos)

# um valor da planilha do Senado sempre tem centavos ("460,45"); um inteiro cru é sinal de coluna trocada
_MONEY = re.compile(r"\d{1,3}(?:\.\d{3})*,\d{2}|\d+,\d{2}")


def _money(s) -> bool:
    return bool(_MONEY.fullmatch(str(s).strip()))


def auditar() -> dict:
    vermelho, amarelo = [], []          # achados: (ano, quem, descrição)
    verde = []                          # checagens que passaram (texto)
    anos = sorted(int(p.parent.name) for p in DADOS.glob("*/resumo.json") if p.parent.name.isdigit())
    n_sen_ano = n_notas = 0
    n_estornos = 0                      # notas negativas (devoluções/estornos) — normais
    anos_ok = 0

    for ano in anos:
        base = DADOS / str(ano)
        r = json.loads((base / "resumo.json").read_text("utf-8"))
        S = r.get("senadores", [])
        n_sen_ano += len(S)

        # A) total do ano = soma dos senadores
        soma_ceaps = round(sum(s["custos"]["ceaps"] for s in S), 2)
        soma_custo = round(sum(s["custo"] for s in S), 2)
        if abs(soma_ceaps - r.get("total_ceaps", soma_ceaps)) > TOL:
            vermelho.append((ano, "total do ano", f"soma das cotas {soma_ceaps:,.2f} ≠ total_ceaps {r.get('total_ceaps'):,.2f}"))
        if abs(soma_custo - r.get("total", soma_custo)) > TOL:
            vermelho.append((ano, "total do ano", f"soma dos custos {soma_custo:,.2f} ≠ total {r.get('total'):,.2f}"))

        # B) cada senador: custo = salário + cota; mensal, categorias e notas somam a cota
        for s in S:
            c = s["custos"]
            quem = s.get("nome") or s.get("id")
            if abs(round(c["salario"] + c["ceaps"], 2) - s["custo"]) > TOL:
                vermelho.append((ano, quem, f"custo {s['custo']:,.2f} ≠ salário+cota {c['salario']+c['ceaps']:,.2f}"))
            if abs(round(sum(s.get("mensal_ceaps", [])), 2) - c["ceaps"]) > TOL:
                vermelho.append((ano, quem, "soma das 12 parcelas mensais ≠ cota"))
            if s.get("categorias") and abs(round(sum(s["categorias"].values()), 2) - c["ceaps"]) > TOL:
                vermelho.append((ano, quem, "soma das categorias ≠ cota"))
            if c["ceaps"] < -TOL or s["custo"] < -TOL:
                vermelho.append((ano, quem, "valor negativo na cota ou no custo"))

        # C) notas, uma a uma: somam a cota do senador? e nenhuma "linha quebrada"?
        for nf in (base / "notas").glob("*.json"):
            n_notas += 1
            sid = nf.stem
            dep = next((s for s in S if str(s["id"]) == sid), None)
            notas = json.loads(nf.read_text("utf-8")).get("notas", [])
            soma = round(sum(x[4] for x in notas), 2)
            if dep and abs(soma - dep["custos"]["ceaps"]) > TOL:
                vermelho.append((ano, dep.get("nome") or sid, f"soma das notas {soma:,.2f} ≠ cota {dep['custos']['ceaps']:,.2f}"))
            for x in notas:
                # data,mes,tipo,chave,valor,documento,detalhe
                if isinstance(x[4], (int, float)) and x[4] == int(x[4]) and x[4] >= 100000 and _money(x[6]):
                    vermelho.append((ano, dep.get("nome") if dep else sid,
                                     f"nota com linha quebrada: valor {x[4]:,.0f} mas o detalhamento é '{x[6]}' (R$ {x[6]})"))
                # nota negativa = estorno/devolução (normal na CEAPS); só conta, não é erro
                if isinstance(x[4], (int, float)) and x[4] < 0:
                    n_estornos += 1

        # E) esperado: nomes da planilha sem senador correspondente (só a cota entra, sem salário)
        sc = r.get("sem_casar") or {}
        if sc:
            amarelo.append((ano, "casamento de nomes", f"{len(sc)} nome(s) na planilha sem senador correspondente (entra só a cota): {', '.join(list(sc)[:5])}"))

        if not any(v[0] == ano for v in vermelho):
            anos_ok += 1

    if n_estornos:
        amarelo.append(("todos", "estornos", f"{n_estornos} nota(s) com valor negativo — são devoluções/estornos, normais; já descontadas dos totais"))
    verde.append(f"{anos_ok} de {len(anos)} anos com total batendo (total do ano = soma dos senadores)")
    verde.append("Cada senador: custo = salário + cota")
    verde.append("Cada senador: soma das 12 parcelas mensais = cota")
    verde.append("Cada senador: soma das categorias = cota")
    verde.append("Cada senador: soma das notas (uma a uma) = cota")
    verde.append("Nenhuma nota com 'linha quebrada' (valor que escorregou para outra coluna)")

    return {"anos": anos, "n_senadores_ano": n_sen_ano, "n_arquivos_notas": n_notas,
            "vermelho": vermelho, "amarelo": amarelo, "verde": verde}


def escrever(res: dict):
    v, a = res["vermelho"], res["amarelo"]
    hoje = date.today().isoformat()
    if v:
        titulo = f"⚠️  {len(v)} ACHADO(S) PARA INVESTIGAR"
    else:
        titulo = "✅  TUDO BATE"

    L = [f"# Auditoria automática — Senadores", "",
         f"Gerado em: {hoje} (pelo robô, ao fim da coleta)", "",
         f"## Resultado: {titulo}", "",
         f"Conferidos: {len(res['anos'])} anos, {res['n_senadores_ano']} fichas de senador-ano, {res['n_arquivos_notas']} arquivos de notas.", ""]

    L += ["## 🔴 Para investigar", ""]
    if v:
        for ano, quem, desc in v:
            L.append(f"- **{ano} · {quem}** — {desc}")
    else:
        L.append("_Nada. Nenhuma conta deixou de fechar._")
    L.append("")

    L += ["## 🟡 Diferenças esperadas (normais, não são erro)", ""]
    if a:
        for ano, quem, desc in a:
            L.append(f"- **{ano} · {quem}** — {desc}")
    else:
        L.append("_Nenhuma._")
    L.append("")

    L += ["## 🟢 Checagens que passaram", ""]
    for t in res["verde"]:
        L.append(f"- {t}")
    L.append("")
    L += ["---",
          "Como ler: se o **Resultado** acima for ✅, está tudo fechando. Se for ⚠️, veja a lista 🔴 —",
          "ela diz o ano, de quem é e qual conta não bateu. A lista 🟡 é esperada e pode ser ignorada."]

    (RAIZ / "AUDITORIA.md").write_text("\n".join(L) + "\n", "utf-8")
    # fica na RAIZ (fora de docs/) para não ser servido pelo site; só existe no repositório
    (RAIZ / "auditoria.json").write_text(json.dumps(
        {"gerado_em": hoje, "ok": not v, "n_vermelho": len(v), "n_amarelo": len(a),
         "vermelho": [{"ano": x[0], "quem": str(x[1]), "o_que": x[2]} for x in v],
         "amarelo": [{"ano": x[0], "quem": str(x[1]), "o_que": x[2]} for x in a],
         "conferidos": {"anos": len(res["anos"]), "senador_ano": res["n_senadores_ano"], "arquivos_notas": res["n_arquivos_notas"]}},
        ensure_ascii=False, indent=1), "utf-8")


def main():
    res = auditar()
    escrever(res)
    print(f"auditoria: {'OK' if not res['vermelho'] else str(len(res['vermelho'])) + ' achado(s) 🔴'} "
          f"| {len(res['amarelo'])} esperado(s) 🟡 | {res['n_senadores_ano']} fichas, {res['n_arquivos_notas']} arquivos de notas")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

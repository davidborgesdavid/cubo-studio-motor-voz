"""Receitas de um cliente no painel: do receitas.json gerado pelo `pp receitas --pagina`, ou do template como reserva."""
from __future__ import annotations

from pathlib import Path
from typing import Any
from urllib.parse import quote

from .base import _e, _json, _lista_de_nomes
from .revisao import Versao, url_arquivo


def receitas_do_cliente(pasta: Path, template: dict[str, Any]) -> tuple[list[dict[str, Any]], bool]:
    """(lista, veio_do_json)."""
    rj = _json(pasta / "receitas" / "receitas.json")
    if isinstance(rj.get("receitas"), list):
        return [r for r in rj["receitas"] if isinstance(r, dict) and r.get("nome")], True
    prop = template.get("proprias") if isinstance(template.get("proprias"), dict) else {}
    saida = []
    for n, o in prop.items():
        o = o if isinstance(o, dict) else {}
        saida.append({"nome": n, "motor": o.get("motor", n), "global": False, "padrao": n == template.get("padrao"),
                      "favorita": False, "descricao": o.get("descricao", ""), "pecas": [],
                      "print": f"{n}.png" if (pasta / "receitas" / f"{n}.png").is_file() else None})
    return saida, False


def secao_receitas(cliente: str, pasta: Path, template: dict[str, Any], versoes_cliente: list[Versao]) -> str:
    lista, do_json = receitas_do_cliente(pasta, template)
    cartoes = []
    for r in lista:
        nome = str(r["nome"])
        usadas = [v for v in versoes_cliente if v.receita == nome]
        n_proj = len({v.projeto for v in usadas})
        selos = "".join(f"<span class='selo'>{t}</span>" for t, ok in
                        (("padrão", r.get("padrao")), ("favorita", r.get("favorita"))) if ok)
        origem = "global" if r.get("global") else "própria"
        if r.get("print"):
            visual = f'<img class="previa" loading="lazy" alt="print da receita {_e(nome)}" ' \
                     f'src="/painel/arquivo/{cliente}/receitas/{quote(str(r["print"]), safe="/?=")}">'
        elif usadas:
            visual = f'<video controls preload="none" aria-label="exemplo da receita {_e(nome)}" src="{url_arquivo(usadas[0])}"></video>' \
                     f'<div class="sub">exemplo real: {_e(usadas[0].projeto)} · {_e(usadas[0].nome)}</div>'
        else:
            visual = '<p class="vazio">sem print e sem vídeo ainda</p>'
        pecas = "".join(f'<span class="chip">{_e(p)}</span>' for p in _lista_de_nomes(r.get("pecas")))
        uso = f"{n_proj} projeto" + ("s" if n_proj != 1 else "") if n_proj else "ainda não usada"
        cartoes.append(f'<div class="cartao"><h3>{_e(nome)}{selos}</h3>'
                       f'<div class="sub">{origem} · motor {_e(r.get("motor"))} · {uso}</div>'
                       f'{visual}<div class="chips">{pecas}</div>'
                       f'{"<p>" + _e(r.get("descricao")) + "</p>" if r.get("descricao") else ""}</div>')
    aviso = "" if do_json else \
        f'<p class="sub">Mostrando só as receitas próprias. Para ver todas, com prints: <code>pp receitas {_e(cliente)} --pagina</code></p>'
    grade = f'<div class="grade">{"".join(cartoes)}</div>' if cartoes else \
        '<p class="vazio">Sem receitas: o cliente usa a receita palco padrão.</p>'
    return "<h2>Receitas</h2>" + aviso + grade

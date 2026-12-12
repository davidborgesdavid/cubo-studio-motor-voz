"""Pastas das vozes salvas do desenhista: onde ficam, quem pode usar, como criar. Só biblioteca padrão.

Fica fora do servidor.py (que importa torch) para ser testada no ambiente do motor (tests/test_servidor_desenhista.py).

Layout: VOZES_DIR/<grupo>/<slug>/ com voz.json + referencia.wav. O grupo é o cliente dono (ex.: "ornamentare",
"cubo") ou "compartilhadas" (de todos). A identidade de uma voz é "grupo/slug" (voz_id). Pastas antigas
VOZES_DIR/<slug>/ com voz.json direto (de antes dos grupos) contam como compartilhadas.

Versões (10/12/2026): <slug>/versoes/vN/{referencia.wav, voz.json} e `ativa: "vN"` no voz.json da raiz. Voz sem
a pasta versoes/ (todas as de antes, e as recém-criadas) é lida como v1 direto da raiz. Na primeira versão nova ela é
migrada: a raiz é COPIADA para versoes/v1 (a referencia.wav e os campos antigos da raiz nunca saem, então o código
antigo continua falando a v1 se voltar). O nome fica só na raiz; os metadados (origem, atributos, semente...) ficam
em cada versão. Gravações de JSON são atômicas (temp + os.replace) e cada voz tem a sua trava.

Regra de acesso: quem manda `cliente` usa as vozes do grupo dele e as compartilhadas; sem `cliente`, só as
compartilhadas. Voz fora disso é tratada como inexistente.
"""
from __future__ import annotations

import json
import logging
import math
import os
import re
import shutil
import threading
import unicodedata
import uuid
from collections.abc import Callable
from datetime import UTC, datetime
from pathlib import Path

log = logging.getLogger("desenhista")

COMPARTILHADAS = "compartilhadas"
CLIENTE = re.compile(r"[a-z0-9][a-z0-9_-]{0,49}")  # sempre com fullmatch: "x" + quebra de linha não passa
SLUG = re.compile(r"[a-z0-9]+(?:-[a-z0-9]+)*")
VELOCIDADE_MIN, VELOCIDADE_MAX = 0.5, 2.0
VERSAO = re.compile(r"v[1-9][0-9]{0,5}")
VERSOES = "versoes"
ORIGENS = ("desenhada", "clonada")
# VOZES_DIR/amostras/<grupo>/<slug>/<versao>.wav: a frase padrão da biblioteca em cada voz (POST /amostras). O nome
# é reservado: nenhum cliente pode se chamar "amostras" (a pasta não é grupo de vozes).
PASTA_AMOSTRAS = "amostras"
PREFIXO_DESENHADA = "Voz desenhada ("  # descrição das vozes desenhadas antes dos metadados estruturados
_DESCRICAO_DESENHADA = re.compile(r"Voz desenhada \(OmniVoice, semente (\d+)[^)]*\): (.*)", re.DOTALL)
# campos que são da voz (raiz), não da versão
_CAMPOS_RAIZ = {"nome", "ativa", "ultima_versao"}

_trava_criacao = threading.Lock()
_travas: dict[str, threading.Lock] = {}
_trava_travas = threading.Lock()


def cliente_valido(cliente: object) -> bool:
    return isinstance(cliente, str) and CLIENTE.fullmatch(cliente) is not None and cliente != PASTA_AMOSTRAS


def slug(nome: str) -> str:
    sem_acento = unicodedata.normalize("NFKD", nome).encode("ascii", "ignore").decode()
    return re.sub(r"[^a-z0-9]+", "-", sem_acento.lower()).strip("-")[:80]


def ler_voz(pasta: Path) -> dict | None:
    """voz.json da pasta (None se ilegível). Avisa no log se o nome não bate com a pasta: quem vale é a pasta."""
    try:
        voz = json.loads((pasta / "voz.json").read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None
    if not isinstance(voz, dict):
        return None
    nome = voz.get("nome")
    if not isinstance(nome, str) or slug(nome) != pasta.name:
        log.warning("voz.json de %s tem nome %r, que não bate com a pasta; a voz é resolvida pela pasta %r",
                    pasta, nome, pasta.name)
    return voz


def _e_voz(pasta: Path) -> bool:
    # pastas com ponto (ex.: .slug.tmp-<uuid>, criação em andamento) nunca são vozes
    return pasta.is_dir() and SLUG.fullmatch(pasta.name) is not None and (pasta / "voz.json").is_file()


def pastas(vozes_dir: Path) -> list[tuple[str, Path]]:
    """(grupo, pasta) de cada voz, incluindo as do layout antigo (grupo compartilhadas)."""
    if not vozes_dir.is_dir():
        return []
    achadas: list[tuple[str, Path]] = []
    for item in sorted(vozes_dir.iterdir()):
        if _e_voz(item):  # layout antigo: VOZES_DIR/<slug>/voz.json
            achadas.append((COMPARTILHADAS, item))
        elif item.is_dir() and cliente_valido(item.name):
            achadas.extend((item.name, voz) for voz in sorted(item.iterdir()) if _e_voz(voz))
    return achadas


def listar(vozes_dir: Path) -> list[dict]:
    """Cada voz com os metadados da versão ativa, mais `ativa`, `versoes` (contagem), cliente e voz_id."""
    vozes = []
    for grupo, pasta in pastas(vozes_dir):
        voz = ler_voz(pasta)
        if voz is None:
            continue
        nome = voz.get("nome") if isinstance(voz.get("nome"), str) else pasta.name
        versao = ativa(pasta, voz)
        meta = (meta_versao(pasta, versao, voz) if versao else None) or estruturar(voz)
        meta.pop("versao", None)
        amostra = caminho_amostra(vozes_dir, f"{grupo}/{pasta.name}", versao) if versao else None
        vozes.append({**meta, "nome": nome, "cliente": grupo, "voz_id": f"{grupo}/{pasta.name}",
                      "ativa": versao, "versoes": len(versoes(pasta)),
                      **({"amostra": amostra.relative_to(vozes_dir).as_posix()} if amostra and amostra.is_file() else {})})
    return sorted(vozes, key=lambda v: (v["cliente"] != COMPARTILHADAS, v["cliente"], v["nome"].casefold()))


def _permitidos(cliente: str | None) -> set[str]:
    return {COMPARTILHADAS} | ({cliente} if cliente_valido(cliente) else set())


def resolver(vozes_dir: Path, *, nome: str | None = None, voz_id: str | None = None,
             cliente: str | None = None) -> Path | None:
    """A pasta da voz que `cliente` pode usar, ou None (inexistente ou de outro dono: o chamador não distingue).

    Com `voz_id` ("grupo/slug"), resolve exatamente essa pasta. Só com `nome` (chamada antiga), procura o slug
    nos grupos permitidos; se ele aparecer em mais de um grupo, avisa no log e prefere o do cliente.
    """
    permitidos = _permitidos(cliente)
    if voz_id is not None:
        partes = voz_id.split("/")
        if len(partes) != 2:
            return None
        grupo, alvo = partes
        if grupo not in permitidos or not cliente_valido(grupo) or SLUG.fullmatch(alvo) is None:
            return None
        candidatas = [vozes_dir / grupo / alvo]
        if grupo == COMPARTILHADAS:
            candidatas.append(vozes_dir / alvo)  # layout antigo
        return next((p for p in candidatas if _e_voz(p)), None)
    if not nome:
        return None
    alvo = slug(nome)
    achadas = [(g, p) for g, p in pastas(vozes_dir) if p.name == alvo]
    if len({g for g, _ in achadas}) > 1:
        log.warning("a voz %r aparece em mais de um grupo (%s); vale a do cliente %r", alvo,
                    ", ".join(sorted({g for g, _ in achadas})), cliente)
    validas = sorted((gp for gp in achadas if gp[0] in permitidos), key=lambda gp: gp[0] != cliente)
    return validas[0][1] if validas else None


def existe(vozes_dir: Path, nome: str) -> bool:
    """O nome já existe em algum grupo (o nome é único entre todos os clientes)."""
    alvo = slug(nome)
    return any(p.name == alvo for _, p in pastas(vozes_dir))


def achar_todas(vozes_dir: Path, nome: str) -> list[Path]:
    alvo = slug(nome)
    return [p for _, p in pastas(vozes_dir) if p.name == alvo]


def criar(vozes_dir: Path, cliente: str, nome: str, escrever: Callable[[Path], dict]) -> dict:
    """Cria VOZES_DIR/<cliente>/<slug>/ sem corrida: `escrever` grava numa pasta temporária (.slug.tmp-<uuid>),
    e a checagem de nome + rename para o nome final acontecem sob uma trava. Nome repetido: FileExistsError."""
    if not cliente_valido(cliente):
        raise ValueError(f"cliente inválido: {cliente!r}")
    alvo = slug(nome)
    if not alvo:
        raise ValueError("nome sem letras ou números")
    grupo = vozes_dir / cliente
    grupo.mkdir(parents=True, exist_ok=True)
    temporaria = grupo / f".{alvo}.tmp-{uuid.uuid4().hex}"
    temporaria.mkdir()
    try:
        voz = escrever(temporaria)
        with _trava_criacao:
            if existe(vozes_dir, nome):
                raise FileExistsError(f"já existe a voz {nome!r}")
            final = grupo / alvo
            try:
                os.rename(temporaria, final)
            except OSError as erro:  # sobra de pasta sem voz.json com o mesmo nome
                raise FileExistsError(f"já existe a pasta {final}") from erro
    except BaseException:
        shutil.rmtree(temporaria, ignore_errors=True)
        raise
    return voz


def chave_prompt(pasta: Path) -> tuple[str, int, int]:
    """Chave do cache de prompt: a pasta + mtime e tamanho da referência (trocar o áudio invalida o cache)."""
    info = (pasta / "referencia.wav").stat()
    return str(pasta), info.st_mtime_ns, info.st_size


def velocidade_padrao(voz: dict) -> float | None:
    """`velocidade` do voz.json, se for número finito entre 0.5 e 2.0 (nem bool nem texto). Senão, avisa e ignora."""
    valor = voz.get("velocidade")
    if valor is None:
        return None
    if (isinstance(valor, bool) or not isinstance(valor, int | float) or not math.isfinite(valor)
            or not VELOCIDADE_MIN <= valor <= VELOCIDADE_MAX):
        log.warning("velocidade inválida no voz.json da voz %r: %r (ignorada)", voz.get("nome"), valor)
        return None
    return float(valor)


def velocidade_efetiva(pedida: float | None, voz: dict) -> float | None:
    """A do pedido; sem ela, a padrão da voz; sem nenhuma, None (ritmo natural)."""
    return pedida if pedida is not None else velocidade_padrao(voz)


def caminho_amostra(vozes_dir: Path, voz_id: str, versao: str) -> Path | None:
    """Onde fica a amostra global da versão; None se o voz_id ("grupo/slug") ou a versão forem inválidos."""
    partes = voz_id.split("/") if isinstance(voz_id, str) else []
    if (len(partes) != 2 or not cliente_valido(partes[0]) or SLUG.fullmatch(partes[1]) is None
            or not isinstance(versao, str) or VERSAO.fullmatch(versao) is None):
        return None
    return vozes_dir / PASTA_AMOSTRAS / partes[0] / partes[1] / f"{versao}.wav"


def apagar_amostras(vozes_dir: Path, grupo: str, slug_voz: str) -> None:
    """Apaga as amostras globais de uma voz (todas as versões). Chamado ao apagar a voz e ao renomear (o slug
    antigo): uma voz nova com o mesmo nome não pode receber a amostra da velha."""
    if not cliente_valido(grupo) or SLUG.fullmatch(slug_voz) is None:
        return
    shutil.rmtree(vozes_dir / PASTA_AMOSTRAS / grupo / slug_voz, ignore_errors=True)


def gravar_amostra(destino: Path, dados: bytes) -> None:
    """Grava a amostra sem deixar arquivo pela metade (temporário + rename)."""
    destino.parent.mkdir(parents=True, exist_ok=True)
    temporario = destino.with_name(f".{destino.name}.tmp-{uuid.uuid4().hex}")
    try:
        temporario.write_bytes(dados)
        os.replace(temporario, destino)
    finally:
        temporario.unlink(missing_ok=True)


# ---- versões ---------------------------------------------------------------------------------------------------

def gravar_json(caminho: Path, dados: dict) -> None:
    """Grava inteiro ou nada: escreve num temporário ao lado e troca com os.replace (atômico no mesmo disco)."""
    temporario = caminho.with_name(f".{caminho.name}.tmp-{uuid.uuid4().hex}")
    try:
        temporario.write_text(json.dumps(dados, ensure_ascii=False, indent=2), encoding="utf-8")
        os.replace(temporario, caminho)
    finally:
        temporario.unlink(missing_ok=True)


def trava(pasta: Path) -> threading.Lock:
    """A trava da voz (pelo slug, que é único entre todos os grupos)."""
    with _trava_travas:
        return _travas.setdefault(pasta.name, threading.Lock())


def _numero(versao: str) -> int:
    return int(versao[1:])


def _vn_validas(pasta: Path) -> list[str]:
    """As pastas versoes/vN completas (referencia.wav + voz.json), em ordem."""
    try:
        itens = list((pasta / VERSOES).iterdir())
    except OSError:
        return []
    achadas = [p.name for p in itens
               if p.is_dir() and VERSAO.fullmatch(p.name) and (p / "referencia.wav").is_file()
               and (p / "voz.json").is_file()]
    return sorted(achadas, key=_numero)


def _tem_versoes(pasta: Path) -> bool:
    """Migrada = versoes/ com ao menos uma vN completa. versoes/ vazia ou só com sobras: vale a raiz (v1)."""
    return bool(_vn_validas(pasta))


def migrada(pasta: Path) -> bool:
    return _tem_versoes(pasta)


def versoes(pasta: Path) -> list[str]:
    """As versões completas da voz, em ordem. Voz antiga (sem versoes/ válida) = ["v1"]."""
    if not _tem_versoes(pasta):
        return ["v1"] if (pasta / "referencia.wav").is_file() else []
    return _vn_validas(pasta)


def ativa(pasta: Path, raiz: dict | None = None) -> str | None:
    """A versão ativa. `ativa` ausente ou apontando para versão que não existe: a mais nova (com aviso)."""
    todas = versoes(pasta)
    if not todas:
        return None
    if not _tem_versoes(pasta):
        return "v1"
    raiz = raiz if raiz is not None else (ler_voz(pasta) or {})
    escolhida = raiz.get("ativa")
    if escolhida in todas:
        return escolhida
    log.warning("voz %s com ativa %r inválida; vale a mais nova (%s)", pasta, escolhida, todas[-1])
    return todas[-1]


def pasta_versao(pasta: Path, versao: str) -> Path | None:
    """Onde estão a referencia.wav e o voz.json da versão (voz antiga: a própria raiz, como v1)."""
    if not isinstance(versao, str) or VERSAO.fullmatch(versao) is None or versao not in versoes(pasta):
        return None
    return pasta if not _tem_versoes(pasta) else pasta / VERSOES / versao


def estruturar(meta: dict) -> dict:
    """Metadados com os campos estruturados preenchidos. Vozes antigas: `origem` pelo prefixo da descrição
    ("Voz desenhada (" = desenhada, senão clonada) e semente/atributos lidos dessa descrição."""
    saida = {k: v for k, v in meta.items() if k not in _CAMPOS_RAIZ}
    descricao = saida.get("descricao") if isinstance(saida.get("descricao"), str) else ""
    achado = _DESCRICAO_DESENHADA.match(descricao)
    if saida.get("origem") not in ORIGENS:
        saida["origem"] = "desenhada" if descricao.startswith(PREFIXO_DESENHADA) else "clonada"
    if saida.get("semente") is None:
        saida["semente"] = int(achado.group(1)) if achado else None
    if not saida.get("atributos"):
        saida["atributos"] = achado.group(2).strip() if achado else None
    for campo in ("texto_referencia", "velocidade", "idioma", "criada_em", "nota"):
        saida.setdefault(campo, None)
    return saida


def meta_versao(pasta: Path, versao: str, raiz: dict | None = None) -> dict | None:
    """Metadados estruturados da versão (com `versao`), ou None se ela não existe ou o voz.json é ilegível."""
    onde = pasta_versao(pasta, versao)
    if onde is None:
        return None
    if onde == pasta:
        meta = raiz if raiz is not None else ler_voz(pasta)
    else:
        try:
            meta = json.loads((onde / "voz.json").read_text(encoding="utf-8"))
        except (OSError, ValueError):
            return None
    if not isinstance(meta, dict):
        return None
    return {**estruturar(meta), "versao": versao}


def referencia(pasta: Path, versao: str | None = None) -> tuple[Path, dict] | None:
    """(pasta com a referencia.wav, metadados) da versão pedida ou da ativa; None se ela não existe."""
    raiz = ler_voz(pasta)
    if raiz is None:
        return None
    versao = versao or ativa(pasta, raiz)
    meta = meta_versao(pasta, versao, raiz) if versao else None
    if meta is None:
        return None
    return pasta_versao(pasta, versao), meta


def _ultima(raiz: dict) -> int:
    valor = raiz.get("ultima_versao")
    return valor if isinstance(valor, int) and not isinstance(valor, bool) and valor > 0 else 0


def _migrar(pasta: Path) -> None:
    """Voz antiga -> versoes/v1 (cópia; a raiz fica como está). Chame com a trava da voz."""
    if _tem_versoes(pasta):
        return
    raiz = ler_voz(pasta)
    if raiz is None or not (pasta / "referencia.wav").is_file():
        raise ValueError(f"voz ilegível em {pasta}")
    if (pasta / VERSOES).exists():  # versoes/ sem vN completa (sobra): fica de lado, escondida, e não se perde
        quebrada = pasta / f".{VERSOES}.sobra-{uuid.uuid4().hex}"
        os.rename(pasta / VERSOES, quebrada)
        log.warning("voz %s tinha versoes/ sem versão completa; guardada em %s", pasta, quebrada.name)
    temporaria = pasta / f".{VERSOES}.tmp-{uuid.uuid4().hex}"
    try:
        (temporaria / "v1").mkdir(parents=True)
        shutil.copy2(pasta / "referencia.wav", temporaria / "v1" / "referencia.wav")
        gravar_json(temporaria / "v1" / "voz.json", {**estruturar(raiz), "versao": "v1"})
        os.rename(temporaria, pasta / VERSOES)
    except BaseException:
        shutil.rmtree(temporaria, ignore_errors=True)
        raise
    gravar_json(pasta / "voz.json", {**raiz, "ativa": "v1", "ultima_versao": max(1, _ultima(raiz))})
    log.info("voz %s migrada para versões (v1)", pasta)


def nova_versao(pasta: Path, escrever: Callable[[Path], dict], ativar: bool = True) -> dict:
    """Cria a próxima versão: `escrever` grava a referencia.wav numa pasta temporária e devolve os metadados.
    Números de versões apagadas não voltam (ultima_versao na raiz). Devolve os metadados com `versao`."""
    with trava(pasta):
        _migrar(pasta)
        raiz = ler_voz(pasta)
        if raiz is None:  # regravar sem o nome apagaria a identidade da voz
            raise ValueError(f"voz.json ilegível em {pasta}")
        existentes = [_numero(p.name) for p in (pasta / VERSOES).iterdir() if VERSAO.fullmatch(p.name)]
        versao = f"v{max([_ultima(raiz), *existentes]) + 1}"
        temporaria = pasta / VERSOES / f".{versao}.tmp-{uuid.uuid4().hex}"
        temporaria.mkdir()
        try:
            meta = estruturar(escrever(temporaria))
            meta["criada_em"] = meta.get("criada_em") or datetime.now(UTC).isoformat(timespec="seconds")
            meta["versao"] = versao
            gravar_json(temporaria / "voz.json", meta)
            os.rename(temporaria, pasta / VERSOES / versao)
        except BaseException:
            shutil.rmtree(temporaria, ignore_errors=True)
            raise
        gravar_json(pasta / "voz.json", {**raiz, "ultima_versao": _numero(versao),
                                         **({"ativa": versao} if ativar else {})})
        return meta


def ativar(pasta: Path, versao: str) -> None:
    """Troca a versão ativa. Versão que não existe: KeyError."""
    with trava(pasta):
        if pasta_versao(pasta, versao) is None:
            raise KeyError(versao)
        if not _tem_versoes(pasta):
            return  # voz antiga: a única versão já é a ativa
        gravar_json(pasta / "voz.json", {**(ler_voz(pasta) or {}), "ativa": versao})


def apagar_versao(pasta: Path, versao: str) -> None:
    """Apaga a pasta da versão. Inexistente: KeyError. A ativa ou a única: ValueError. A referencia.wav original
    da raiz nunca é apagada."""
    with trava(pasta):
        if pasta_versao(pasta, versao) is None:
            raise KeyError(versao)
        if len(versoes(pasta)) == 1:
            raise ValueError(f"{versao} é a única versão da voz")
        if versao == ativa(pasta):
            raise ValueError(f"{versao} é a versão ativa; ative outra antes de apagar")
        shutil.rmtree(pasta / VERSOES / versao)


def renomear(vozes_dir: Path, pasta: Path, novo_nome: str) -> Path:
    """Troca o nome (e a pasta, se o slug mudar). O nome continua único entre todos os grupos: FileExistsError."""
    alvo = slug(novo_nome)
    if not alvo:
        raise ValueError("nome sem letras ou números")
    with _trava_criacao, trava(pasta):
        raiz = ler_voz(pasta)
        if raiz is None:
            raise KeyError(pasta.name)
        destino = pasta.parent / alvo
        if alvo != pasta.name:
            if existe(vozes_dir, novo_nome):
                raise FileExistsError(f"já existe a voz {novo_nome!r}")
            if destino.exists():  # no Linux, os.rename troca uma pasta vazia de destino sem erro
                raise FileExistsError(f"já existe a pasta {destino}")
            try:
                os.rename(pasta, destino)
            except OSError as erro:
                raise FileExistsError(f"já existe a pasta {destino}") from erro
            apagar_amostras(vozes_dir, pasta.parent.name, pasta.name)
        gravar_json(destino / "voz.json", {**raiz, "nome": novo_nome.strip()})
    return destino


def info_versoes(pasta: Path, grupo: str) -> dict:
    """Histórico da voz: nome, voz_id, ativa e cada versão com os metadados e `ativa` (bool)."""
    raiz = ler_voz(pasta) or {}
    escolhida = ativa(pasta, raiz)
    lista = []
    for versao in versoes(pasta):
        meta = meta_versao(pasta, versao, raiz)
        if meta is not None:
            lista.append({**meta, "ativa": versao == escolhida})
    nome = raiz.get("nome") if isinstance(raiz.get("nome"), str) else pasta.name
    return {"nome": nome, "cliente": grupo, "voz_id": f"{grupo}/{pasta.name}", "ativa": escolhida, "versoes": lista}


MAX_NOTA = 300


def metadados(*, origem: str, atributos: str, semente: int | None, nota: str,
              velocidade: float | None) -> dict:
    """Campos estruturados vindos do pedido (POST /vozes). Vazio vira None (origem None = inferida depois).
    Valor fora da faixa: ValueError."""
    origem = (origem or "").strip() or None
    if origem is not None and origem not in ORIGENS:
        raise ValueError(f"origem inválida: {origem!r} (opções: {', '.join(ORIGENS)})")
    if semente is not None and (isinstance(semente, bool) or not 0 <= semente <= 2**31 - 1):
        raise ValueError("semente fora da faixa")
    if velocidade is not None and not (math.isfinite(velocidade) and VELOCIDADE_MIN <= velocidade <= VELOCIDADE_MAX):
        raise ValueError(f"velocidade fora de {VELOCIDADE_MIN}–{VELOCIDADE_MAX}")
    nota = (nota or "").strip()
    if len(nota) > MAX_NOTA:
        raise ValueError(f"nota com mais de {MAX_NOTA} caracteres")
    return {"origem": origem, "atributos": (atributos or "").strip() or None, "semente": semente,
            "nota": nota or None, "velocidade": velocidade}


def da_dona(vozes_dir: Path, voz_id: str, cliente: str | None) -> Path | None:
    """A pasta da voz só se `cliente` for o dono (sem cliente: só as compartilhadas). Quem só pode usar uma
    compartilhada não pode trocar a versão dela para todos."""
    dono = cliente if cliente is not None else COMPARTILHADAS
    if not isinstance(voz_id, str) or voz_id.split("/")[0] != dono:
        return None
    return resolver(vozes_dir, voz_id=voz_id, cliente=cliente)

"""Narração dos comerciais: orçamento, geração e voz guardada, sem cobrar duas vezes.

A ordem de cada pedido é a garantia: gravar `enviado` (com fsync) -> enviar uma vez só -> gravar a resposta como veio
e o gasto (com fsync) -> só então cortar. Um pedido achado em `enviado` sem resposta no disco pode ter sido cobrado:
procura-se a voz no histórico e nunca se reenvia sozinho.

Estados de um pedido: a_enviar -> enviado -> recebido (pago e no disco) -> pago (cortado e guardado);
`incerto` (a resposta se perdeu) e `dispensado` (a voz apareceu por outro caminho).

Vale para um processo só: a trava é do processo, e dois motores na mesma pasta poderiam pagar o mesmo texto.
"""
import hashlib
import json
import logging
import math
import os
import re
import secrets
import subprocess
import tempfile
import threading
import time
from collections.abc import Callable, Iterator
from datetime import datetime
from pathlib import Path
from typing import Any

from motor.arquivos import ler_json
from motor.base import ErroDeJob
from motor.eleven import FUSO, Eleven, ErroEleven, Fala, Saldo
from motor.narracao_texto import Cena, conferir_cenas, cortar_mp3, dividir, juntar, palavras, por_pausas

log = logging.getLogger(__name__)

VOZES = {"elvis": ("zNEsdgTUa3ndwKry8Xcq", "eleven_v3")}
VALIDADE_S = 24 * 3600
SALDO_VALE_S = 60
TENTATIVAS_HISTORICO = 3
ESPERA_HISTORICO_S = 3.0
FOLGA_RELOGIO_S = 2
PAUSA_S = 0.18
PAUSA_FINAL_S = 0.05
FFPROBE_TIMEOUT_S = 30
_ID_ORCAMENTO = re.compile(r"o_[0-9a-f]{24}")
_PROJETO = re.compile(r"[a-z0-9][a-z0-9_-]{0,99}")


# --- disco -----------------------------------------------------------------------------------------------------

def _fsync_pasta(pasta: Path) -> None:
    fd = os.open(pasta, os.O_RDONLY)
    try:
        os.fsync(fd)
    finally:
        os.close(fd)


def _gravar_bytes(caminho: Path, dados: bytes) -> None:
    """Escrita atômica e durável. (`escrever_json` é atômica, mas não faz fsync: numa queda de energia o registro
    de um pedido pago poderia sumir.)"""
    tmp = caminho.with_name(f".{caminho.name}.{secrets.token_hex(4)}.tmp")
    try:
        with tmp.open("wb") as f:
            f.write(dados)
            f.flush()
            os.fsync(f.fileno())
        os.replace(tmp, caminho)
        _fsync_pasta(caminho.parent)
    finally:
        tmp.unlink(missing_ok=True)


def _gravar_json(caminho: Path, dados: dict[str, Any]) -> None:
    _gravar_bytes(caminho, json.dumps(dados, ensure_ascii=False, indent=2).encode())


def _acrescentar(caminho: Path, dados: dict[str, Any]) -> None:
    """Uma linha a mais, com fsync. A quebra vem antes também, para uma linha cortada por queda não estragar esta."""
    novo = not caminho.exists()
    with caminho.open("a+b") as f:
        f.seek(0, os.SEEK_END)
        if f.tell() > 0:
            f.seek(-1, os.SEEK_END)
            if f.read(1) != b"\n":
                f.write(b"\n")
        f.write(json.dumps(dados, ensure_ascii=False).encode() + b"\n")
        f.flush()
        os.fsync(f.fileno())
    if novo:
        _fsync_pasta(caminho.parent)


def _duracao(audio: Path) -> float:
    ambiente = {"PATH": os.environ.get("PATH", ""), "HOME": os.environ.get("HOME", "")}
    try:
        r = subprocess.run(["ffprobe", "-v", "error", "-show_entries", "format=duration", "-of", "csv=p=0", str(audio)],
                           capture_output=True, text=True, timeout=FFPROBE_TIMEOUT_S, env=ambiente)
        dur = float(r.stdout.strip())
    except (OSError, subprocess.TimeoutExpired, ValueError):
        raise ErroDeJob("FFMPEG_FALHOU", "Não deu para medir a duração do áudio.") from None
    if not math.isfinite(dur) or dur <= 0:
        raise ErroDeJob("FFMPEG_FALHOU", "Não deu para medir a duração do áudio.")
    return round(dur, 3)


def _chave(voz_id: str, modelo: str, texto: str) -> str:
    return hashlib.sha256(f"{voz_id}|{modelo}|pt|{texto}".encode()).hexdigest()


class _Execucao:
    def __init__(self) -> None:
        self.fim = threading.Event()
        self.erro: ErroDeJob | None = None


class Narracao:
    def __init__(self, eleven: Eleven | None, pasta: Path, agora: Callable[[], float] = time.time) -> None:
        self._eleven = eleven
        self._agora = agora
        self._raiz = pasta
        self._orcamentos, self._bruto, self._vozes, self._gastos = (
            pasta / n for n in ("orcamentos", "bruto", "vozes", "gastos"))
        self._trava = threading.Lock()  # uma geração por vez, no processo inteiro
        self._mutex = threading.Lock()  # só a lista de execuções
        self._execucoes: dict[str, _Execucao] = {}
        self._trava_saldo = threading.Lock()
        self._saldo_lido: Saldo | None = None
        self._saldo_em: float | None = None
        if eleven is not None:
            for p in (self._orcamentos, self._bruto, self._vozes, self._gastos):
                p.mkdir(parents=True, exist_ok=True)
            _fsync_pasta(pasta)
            self._retomar()

    @property
    def ligada(self) -> bool:
        return self._eleven is not None

    @property
    def gerando(self) -> bool:
        with self._mutex:
            return any(not e.fim.is_set() for e in self._execucoes.values())

    # --- entradas públicas -------------------------------------------------------------------------------------

    def estimar(self, projeto: str, cenas: list[Cena], voz: str = "elvis", refazer: list[str] = [],
                inteira: bool = False) -> dict:
        self._exigir_ligada()
        self._conferir_projeto(projeto)
        if voz not in VOZES:
            raise ErroDeJob("ENTRADA_INVALIDA", f"Voz desconhecida. Disponíveis: {', '.join(VOZES)}.")
        conferir_cenas(cenas)
        if set(refazer) - {c.id for c in cenas}:
            raise ErroDeJob("ENTRADA_INVALIDA", "`refazer` cita uma cena que não está no roteiro.")
        voz_id, modelo = VOZES[voz]
        itens = []
        for c in cenas:
            chave = _chave(voz_id, modelo, c.texto)
            existe = self._guardada(chave, projeto, c.id) is not None
            # Só se força o que já existia: dois orçamentos iguais feitos antes da primeira voz são um pedido só.
            forcar = existe and (inteira or c.id in refazer)
            itens.append({"id": c.id, "texto": c.texto, "chave": chave, "forcar": forcar,
                          "situacao": "guardada" if existe and not forcar else "gerar", "creditos_max": 0,
                          "_existe": existe})
        nenhuma = not any(i.pop("_existe") for i in itens)
        faltam = [i for i in itens if i["situacao"] == "gerar"]
        if faltam and (inteira or nenhuma):
            pedidos = [self._pedido(1, "tomada", itens, juntar(cenas))]
            for i in itens:
                i["creditos_max"] = len(i["texto"])
        else:
            pedidos = self._pedidos_por_cena(faltam)
        orc = {"id": f"o_{secrets.token_hex(12)}", "projeto": projeto, "criado_em": self._agora(), "estado": "aberto",
               "erro": None, "voz": voz, "voz_id": voz_id, "modelo": modelo, "inteira": inteira, "cenas": itens,
               "pedidos": pedidos, "escolhas": {}, "resultado": None}
        teto = sum(p["teto"] for p in pedidos)

        avisos = []
        gasto, incerto = self._somar(projeto)
        if incerto:
            avisos.append(f"{incerto} créditos podem ter sido cobrados num pedido que ficou sem resposta.")
        if any(x["estado"] == "recebido" for p in pedidos for _, x in self._pendentes(orc, p)):
            avisos.append("Já há uma voz paga deste texto que não pôde ser cortada. Gerar este orçamento tenta "
                          "aproveitá-la antes de gastar.")
        try:
            saldo = self._saldo()
        except ErroEleven:
            saldo = None
            avisos.append("Não deu para ler o saldo da ElevenLabs agora.")
        if saldo and teto > saldo.restante:
            avisos.append(f"O saldo ({saldo.restante}) não cobre o teto deste orçamento ({teto}).")
        self._salvar(orc)
        return {"orcamento": orc["id"], "creditos_max": teto,
                "cenas": [{"id": i["id"], "caracteres": len(i["texto"]), "situacao": i["situacao"],
                           "creditos_max": i["creditos_max"]} for i in itens],
                "pedidos": len(pedidos), "saldo": self._saldo_dict(saldo),
                "saldo_depois_min": saldo.restante - teto if saldo else None,
                "gasto_no_projeto": gasto, "avisos": avisos}

    def gerar(self, projeto: str, orcamento: str, espera_s: float = 0) -> dict:
        self._exigir_ligada()
        with self._mutex:
            orc = self._abrir(projeto, orcamento)
            execucao = self._execucoes.get(orcamento)
            if execucao is None:
                if orc["estado"] == "aberto" and self._agora() - orc["criado_em"] > VALIDADE_S:
                    raise ErroDeJob("ORCAMENTO_INVALIDO", "Este orçamento venceu (24 h). Estime de novo.")
                if orc["estado"] != "pronto":
                    execucao = self._execucoes[orcamento] = _Execucao()
                    # Não é daemon: num desligamento normal, a voz que está sendo paga ainda chega ao disco.
                    threading.Thread(target=self._rodar, args=(orcamento, execucao), name="narracao").start()
        if execucao is not None:
            if not execucao.fim.wait(max(0.0, espera_s)):
                return {"orcamento": orcamento, "situacao": "gerando"}
            # Quem recebe o fim tira a execução da lista. Uma falha sem ninguém esperando fica aqui até ser contada;
            # só o pedido seguinte tenta de novo.
            with self._mutex:
                if self._execucoes.get(orcamento) is execucao:
                    del self._execucoes[orcamento]
            if execucao.erro is not None:
                raise ErroDeJob(execucao.erro.codigo, execucao.erro.mensagem)
            orc = self._abrir(projeto, orcamento)
        return {"orcamento": orcamento, "situacao": "pronto", **orc["resultado"],
                "gasto_no_projeto": self._somar(projeto)[0], "saldo": self._saldo_ou_nada(),
                "cenas": [{"id": c["id"], "dur": self._versao(c["chave"], orc["escolhas"][c["id"]])["dur"]}
                          for c in orc["cenas"]]}

    def pacote(self, projeto: str, orcamento: str) -> list[dict]:
        orc = self._abrir(projeto, orcamento)
        if orc["estado"] != "pronto":
            raise ErroDeJob("ORCAMENTO_INVALIDO", "A voz deste orçamento ainda não está pronta.")
        saida = []
        for c in orc["cenas"]:
            versao = orc["escolhas"][c["id"]]
            v = self._versao(c["chave"], versao)
            saida.append({"id": c["id"], "dur": v["dur"], "texto": c["texto"], "palavras": v["palavras"],
                          "arquivo": f"{c['id']}-{versao}.mp3",
                          "mp3": (self._vozes / c["chave"] / f"{versao}.mp3").read_bytes()})
        return saida

    def conta(self, projeto: str) -> dict:
        self._conferir_projeto(projeto)
        gasto, incerto = self._somar(projeto)
        return {"gasto_no_projeto": gasto, "gasto_incerto": incerto, "saldo": self._saldo_ou_nada()}

    # --- orçamento ---------------------------------------------------------------------------------------------

    def _exigir_ligada(self) -> None:
        if self._eleven is None:
            raise ErroDeJob("NARRACAO_DESLIGADA", "A voz da ElevenLabs não está ligada: falta a chave no servidor.")

    @staticmethod
    def _conferir_projeto(projeto: str) -> None:
        if not isinstance(projeto, str) or not _PROJETO.fullmatch(projeto):
            raise ErroDeJob("ENTRADA_INVALIDA", "Nome de projeto inválido.")

    def _abrir(self, projeto: str, orcamento: str) -> dict:
        invalido = ErroDeJob("ORCAMENTO_INVALIDO", "Orçamento não encontrado neste projeto. Estime de novo.")
        if not isinstance(orcamento, str) or not _ID_ORCAMENTO.fullmatch(orcamento):
            raise invalido
        try:
            orc = ler_json(self._orcamentos / f"{orcamento}.json")
        except FileNotFoundError:
            raise invalido from None
        if orc["projeto"] != projeto:
            raise invalido
        return orc

    def _salvar(self, orc: dict) -> None:
        _gravar_json(self._orcamentos / f"{orc['id']}.json", orc)

    @staticmethod
    def _pedido(n: int, tipo: str, cenas: list[dict], texto: str) -> dict:
        return {"n": n, "tipo": tipo, "cenas": [c["id"] for c in cenas], "texto": texto, "teto": len(texto),
                "estado": "a_enviar", "enviado_em": None, "gasto": None, "gasto_estimado": False}

    def _pedidos_por_cena(self, faltam: list[dict]) -> list[dict]:
        """Um pedido por texto: duas cenas com a mesma fala dividem a mesma voz."""
        por_chave: dict[str, list[dict]] = {}
        for c in faltam:
            por_chave.setdefault(c["chave"], []).append(c)
        for grupo in por_chave.values():
            grupo[0]["creditos_max"] = len(grupo[0]["texto"])
        return [self._pedido(n, "cena", g, g[0]["texto"]) for n, g in enumerate(por_chave.values(), 1)]

    @staticmethod
    def _cenas_do(orc: dict, ped: dict) -> list[dict]:
        por_id = {c["id"]: c for c in orc["cenas"]}
        return [por_id[i] for i in ped["cenas"]]

    # --- vozes guardadas ---------------------------------------------------------------------------------------

    def _indice(self, chave: str) -> dict:
        try:
            return ler_json(self._vozes / chave / "indice.json")
        except FileNotFoundError:
            return {"atual": None, "versoes": {}, "projetos": {}}

    def _guardada(self, chave: str, projeto: str, cena: str) -> str | None:
        """Versão que esta cena usa: a que o projeto já tem, senão a atual do texto."""
        ind = self._indice(chave)
        for v in (ind["projetos"].get(f"{projeto}/{cena}"), ind["atual"]):
            if v in ind["versoes"] and (self._vozes / chave / f"{v}.mp3").is_file():
                return v
        return None

    def _versao(self, chave: str, versao: str) -> dict:
        return self._indice(chave)["versoes"][versao]

    def _guardar_voz(self, chave: str, mp3: bytes, dur: float, tempos: list[dict], texto: str) -> str:
        pasta = self._vozes / chave
        if not pasta.exists():
            pasta.mkdir()
            _fsync_pasta(self._vozes)
        versao = hashlib.sha256(mp3).hexdigest()[:8]
        _gravar_bytes(pasta / f"{versao}.mp3", mp3)
        ind = self._indice(chave)
        ind["versoes"][versao] = {"dur": dur, "texto": texto, "palavras": tempos, "em": self._agora()}
        ind["atual"] = versao
        _gravar_json(pasta / "indice.json", ind)
        return versao

    # --- gasto e saldo -----------------------------------------------------------------------------------------

    def _linhas(self, projeto: str) -> dict[tuple[str, int], dict]:
        """Última linha de cada pedido: um incerto que depois foi achado passa a valer como pago."""
        linhas: dict[tuple[str, int], dict] = {}
        try:
            texto = (self._gastos / f"{projeto}.jsonl").read_text(encoding="utf-8", errors="replace")
        except FileNotFoundError:
            return linhas
        for crua in texto.splitlines():
            try:
                d = json.loads(crua)
                linhas[(d["orcamento"], d["n"])] = d
            except (ValueError, KeyError, TypeError):
                continue  # linha cortada por uma queda; `_retomar` a refaz a partir do bruto
        return linhas

    def _somar(self, projeto: str) -> tuple[int, int]:
        linhas = self._linhas(projeto).values()
        return (sum(d["creditos"] for d in linhas if d["situacao"] == "pago"),
                sum(d["creditos"] for d in linhas if d["situacao"] == "incerto"))

    def _registrar(self, orc: dict, ped: dict, situacao: str, creditos: int, estimado: bool,
                   historico_id: str | None) -> None:
        antes = self._linhas(orc["projeto"]).get((orc["id"], ped["n"]))
        if antes and (antes["situacao"] == "pago" or antes["situacao"] == situacao):
            return
        _acrescentar(self._gastos / f"{orc['projeto']}.jsonl", {
            "em": datetime.fromtimestamp(self._agora(), FUSO).isoformat(), "orcamento": orc["id"], "n": ped["n"],
            "situacao": situacao, "creditos": creditos, "estimado": estimado, "historico_id": historico_id,
            "cenas": ped["cenas"]})

    def _ids_usados(self) -> set[str]:
        return {d["historico_id"] for f in self._gastos.glob("*.jsonl") for d in self._linhas(f.stem).values()
                if d.get("historico_id")}

    def _saldo(self) -> Saldo:
        with self._trava_saldo:
            if (self._saldo_lido is None or self._saldo_em is None
                    or not 0 <= self._agora() - self._saldo_em <= SALDO_VALE_S):
                self._saldo_lido = None
                self._saldo_lido = self._eleven.saldo()
                self._saldo_em = self._agora()
            return self._saldo_lido

    def _esquecer_saldo(self) -> None:
        with self._trava_saldo:
            self._saldo_lido = None

    @staticmethod
    def _saldo_dict(saldo: Saldo | None) -> dict | None:
        return saldo and {"restante": saldo.restante, "limite": saldo.limite, "renova_em": saldo.renova_em}

    def _saldo_ou_nada(self) -> dict | None:
        try:
            return self._saldo_dict(self._saldo()) if self._eleven else None
        except ErroEleven:
            return None

    # --- geração -----------------------------------------------------------------------------------------------

    def _rodar(self, orcamento: str, execucao: _Execucao) -> None:
        try:
            with self._trava:
                orc = ler_json(self._orcamentos / f"{orcamento}.json")
                if orc["estado"] != "pronto":
                    self._processar(orc)
        except ErroDeJob as e:
            execucao.erro = e
        except BaseException as e:  # noqa: BLE001 - quem espera precisa de uma resposta
            # Só o tipo: a mensagem de uma exceção qualquer poderia trazer o texto do roteiro.
            log.error("narração %s: falha interna (%s)", orcamento, type(e).__name__)
            execucao.erro = ErroDeJob("NARRACAO_FALHOU", "A narração falhou por um erro interno. Repetir o mesmo "
                                                         "orçamento não paga de novo o que já foi gerado.")
        finally:
            execucao.fim.set()

    def _processar(self, orc: dict) -> None:
        try:
            orc["estado"], orc["erro"] = "gerando", None
            self._salvar(orc)
            self._replanejar(orc)
            for ped in orc["pedidos"]:
                if ped["estado"] in ("enviado", "incerto"):
                    self._recuperar(orc, ped)
                if ped["estado"] == "a_enviar":
                    self._enviar(orc, ped)
                if ped["estado"] == "recebido":
                    self._cortar(orc, ped)
            self._concluir(orc)
        except Exception as e:
            erro = ErroDeJob(e.codigo, e.mensagem) if isinstance(e, ErroEleven) else e
            incerto = any(p["estado"] in ("enviado", "incerto") for p in orc["pedidos"])
            orc["estado"] = "incerto" if incerto else "falhou"
            orc["erro"] = ({"codigo": erro.codigo, "mensagem": erro.mensagem} if isinstance(erro, ErroDeJob)
                           else {"codigo": "NARRACAO_FALHOU", "mensagem": "erro interno"})
            try:
                self._salvar(orc)
            except OSError:  # o disco já diz `gerando`, que se retoma do mesmo jeito
                log.error("narração %s: não deu para gravar o estado", orc["id"])
            raise erro from None

    def _replanejar(self, orc: dict) -> None:
        """Passo 1: o que apareceu em `vozes/` desde a estimativa não se gera."""
        for ped in orc["pedidos"]:
            if ped["estado"] == "a_enviar":
                self._aproveitar_pendentes(orc, ped)
        prontas = {c["id"]: v for c in orc["cenas"] if not c["forcar"]
                   and (v := self._guardada(c["chave"], orc["projeto"], c["id"]))}
        pedidos = []
        for ped in orc["pedidos"]:
            tem = [i for i in ped["cenas"] if i in prontas]
            if ped["estado"] != "a_enviar" or not tem:
                pedidos.append(ped)
            elif len(tem) == len(ped["cenas"]):
                ped["estado"] = "dispensado"
                pedidos.append(ped)
            elif ped["tipo"] == "tomada" and not orc["inteira"]:
                # A tomada nunca foi enviada, então a numeração pode recomeçar. O teto só diminui.
                # Recomeça: cada cena que resta também pode ter um pedido igual pendente.
                orc["pedidos"] = self._pedidos_por_cena([c for c in orc["cenas"] if c["id"] not in prontas])
                return self._replanejar(orc)
            else:
                pedidos.append(ped)
        orc["pedidos"] = pedidos
        a_gerar = {i for p in pedidos if p["estado"] != "dispensado" for i in p["cenas"]}
        for c in orc["cenas"]:
            if c["id"] in orc["escolhas"] or c["id"] in a_gerar:
                continue
            if c["id"] not in prontas:
                raise ErroDeJob("ORCAMENTO_INVALIDO", f'A voz guardada da cena "{c["id"]}" não está mais aqui. '
                                                      "Estime de novo.")
            orc["escolhas"][c["id"]] = prontas[c["id"]]
        self._salvar(orc)

    def _pendentes(self, orc: dict, ped: dict) -> Iterator[tuple[dict, dict]]:
        """Pedidos iguais de outros orçamentos que gastaram (ou talvez) e ainda não viraram voz guardada."""
        chaves = [c["chave"] for c in self._cenas_do(orc, ped)]
        for arquivo in sorted(self._orcamentos.glob("o_*.json")):
            if arquivo.stem == orc["id"]:
                continue
            outro = ler_json(arquivo)
            for p in outro["pedidos"]:
                if (p["estado"] in ("enviado", "incerto", "recebido")
                        and [c["chave"] for c in self._cenas_do(outro, p)] == chaves):
                    yield outro, p

    def _aproveitar_pendentes(self, orc: dict, ped: dict) -> None:
        cenas = self._cenas_do(orc, ped)
        if any(c["forcar"] for c in cenas):
            return  # pediu outra gravação de propósito
        for outro, p in self._pendentes(orc, ped):
            if all(self._guardada(c["chave"], orc["projeto"], c["id"]) for c in cenas):
                return
            try:
                if p["estado"] != "recebido":
                    self._recuperar(outro, p)
                if p["estado"] == "recebido":
                    self._cortar(outro, p)
            except ErroDeJob as e:
                if e.codigo not in ("VOZ_INCERTA", "TEMPOS_INESPERADOS"):
                    raise  # o corte não está funcionando: gerar agora só pagaria mais uma voz sem corte
                if p["enviado_em"] >= orc["criado_em"]:
                    raise ErroDeJob(e.codigo, "Um pedido igual a este, feito depois desta estimativa, já foi ou pode "
                                              "ter sido cobrado e não deu voz. Estime de novo para decidir.") from None

    def _enviar(self, orc: dict, ped: dict) -> None:
        falta = sum(p["teto"] for p in orc["pedidos"] if p["estado"] == "a_enviar")
        try:
            saldo = self._saldo()
        except ErroEleven as e:
            if e.codigo == "CHAVE_RECUSADA":
                raise
            raise ErroDeJob("SALDO_INDISPONIVEL", "Não deu para ler o saldo da ElevenLabs; nada foi gerado.") from None
        if falta > saldo.restante:
            raise ErroDeJob("SALDO_INSUFICIENTE", f"Faltam créditos: este orçamento pode gastar até {falta} e o saldo "
                                                  f"é {saldo.restante}.")
        ped["estado"], ped["enviado_em"] = "enviado", self._agora()
        try:
            self._salvar(orc)
        except Exception:
            ped["estado"], ped["enviado_em"] = "a_enviar", None
            raise
        try:
            # Um envio só, sem nova tentativa. A resposta vai para o disco antes de qualquer outra coisa.
            self._receber(orc, ped, self._eleven.falar(ped["texto"], orc["voz_id"], orc["modelo"]))
        except ErroEleven as e:
            if e.cobrado == "nao":
                ped["estado"], ped["enviado_em"] = "a_enviar", None
                self._salvar(orc)
                raise
            self._recuperar(orc, ped)
        except Exception as e:  # noqa: BLE001 - sem saber o que houve, pode ter sido cobrado
            log.error("narração %s: falha depois do envio (%s)", orc["id"], type(e).__name__)
            self._recuperar(orc, ped)
        finally:
            self._esquecer_saldo()

    def _arquivos_do_bruto(self, orc: dict, ped: dict) -> tuple[Path, Path]:
        nome = f"{orc['id']}-{ped['n']}"
        return self._bruto / f"{nome}.mp3", self._bruto / f"{nome}.json"

    def _receber(self, orc: dict, ped: dict, fala: Fala) -> None:
        """Passo 5: a resposta como veio. O JSON vai por último e é ele que diz que o bruto está completo."""
        mp3, dados = self._arquivos_do_bruto(orc, ped)
        _gravar_bytes(mp3, fala.audio)
        _gravar_json(dados, {"alinhamento": fala.alinhamento, "custo": fala.custo, "historico_id": fala.historico_id,
                             "recebido_em": self._agora()})
        self._adotar_bruto(orc, ped)

    def _adotar_bruto(self, orc: dict, ped: dict) -> bool:
        """Se a resposta está no disco, registra o gasto e marca `recebido`. Pode repetir sem somar de novo."""
        mp3, dados = self._arquivos_do_bruto(orc, ped)
        if not (dados.is_file() and mp3.is_file()):
            return False
        d = ler_json(dados)
        estimado = d["custo"] is None or d["custo"] < 0
        creditos = ped["teto"] if estimado else d["custo"]
        self._registrar(orc, ped, "pago", creditos, estimado, d["historico_id"])
        ped["estado"], ped["gasto"], ped["gasto_estimado"] = "recebido", creditos, estimado
        self._salvar(orc)
        return True

    def _marcar_incerto(self, orc: dict, ped: dict) -> None:
        self._registrar(orc, ped, "incerto", ped["teto"], True, None)
        ped["estado"] = "incerto"
        self._salvar(orc)

    def _recuperar(self, orc: dict, ped: dict) -> None:
        """Pedido enviado sem resposta: usa o que houver no disco ou no histórico. Nunca reenvia."""
        if self._adotar_bruto(orc, ped):
            return
        self._marcar_incerto(orc, ped)
        cenas = self._cenas_do(orc, ped)
        vozes = {c["id"]: self._guardada(c["chave"], orc["projeto"], c["id"]) for c in cenas}
        if all(vozes.values()) and not any(c["forcar"] for c in cenas):
            # A mesma fala já foi gerada por outro orçamento. O gasto deste continua incerto na conta.
            orc["escolhas"].update(vozes)
            ped["estado"] = "dispensado"
            self._salvar(orc)
            return
        for tentativa in range(TENTATIVAS_HISTORICO):
            if tentativa:
                time.sleep(ESPERA_HISTORICO_S)
            fala = self._eleven.procurar(ped["texto"], orc["voz_id"], orc["modelo"],
                                         int(ped["enviado_em"]) - FOLGA_RELOGIO_S, self._ids_usados())
            if fala is not None:
                self._receber(orc, ped, fala)
                self._esquecer_saldo()
                return
        raise ErroDeJob("VOZ_INCERTA", f"A resposta da ElevenLabs se perdeu e a voz não apareceu no histórico. Até "
                                       f"{ped['teto']} créditos podem ter sido cobrados. Repetir este orçamento só "
                                       "procura de novo, não gasta.")

    def _cortar(self, orc: dict, ped: dict) -> None:
        """Passo 6: corta tudo antes de guardar qualquer cena. Se falhar, repetir refaz só isto."""
        mp3, dados = self._arquivos_do_bruto(orc, ped)
        cenas = self._cenas_do(orc, ped)
        todas = palavras(ler_json(dados)["alinhamento"])
        feitas = []
        with tempfile.TemporaryDirectory(prefix="narracao-") as tmp:
            if ped["tipo"] == "tomada":
                partes = dividir(todas, [Cena(id=c["id"], texto=c["texto"]) for c in cenas], _duracao(mp3))
                for i, (c, (a, b, tempos)) in enumerate(zip(cenas, partes, strict=True)):
                    alvo = Path(tmp) / f"{i}.mp3"
                    cortar_mp3(mp3, alvo, a, b)
                    feitas.append(([c], alvo.read_bytes(), _duracao(alvo), tempos))
            else:
                c = cenas[0]
                [(_, _, tempos)] = dividir(todas, [Cena(id=c["id"], texto=c["texto"])], _duracao(mp3))
                entra = 0.0 if c["id"] == orc["cenas"][0]["id"] else PAUSA_S
                sai = PAUSA_FINAL_S if c["id"] == orc["cenas"][-1]["id"] else PAUSA_S
                alvo = Path(tmp) / "0.mp3"
                por_pausas(mp3, alvo, entra, sai)
                tempos = [{**p, "inicio": round(p["inicio"] + entra, 3), "fim": round(p["fim"] + entra, 3)}
                          for p in tempos]
                feitas.append((cenas, alvo.read_bytes(), _duracao(alvo), tempos))
        for donas, audio, dur, tempos in feitas:
            versao = self._guardar_voz(donas[0]["chave"], audio, dur, tempos, donas[0]["texto"])
            for c in donas:
                orc["escolhas"][c["id"]] = versao
        ped["estado"] = "pago"
        self._salvar(orc)

    def _concluir(self, orc: dict) -> None:
        for c in orc["cenas"]:
            ind, dono, versao = self._indice(c["chave"]), f"{orc['projeto']}/{c['id']}", orc["escolhas"][c["id"]]
            if ind["projetos"].get(dono) != versao:
                ind["projetos"][dono] = versao
                _gravar_json(self._vozes / c["chave"] / "indice.json", ind)
        pagos = [p for p in orc["pedidos"] if p["estado"] == "pago"]
        orc["resultado"] = {"gasto": sum(p["gasto"] for p in pagos),
                            "gasto_estimado": any(p["gasto_estimado"] for p in pagos)}
        orc["estado"] = "pronto"
        self._salvar(orc)

    # --- subida ------------------------------------------------------------------------------------------------

    def _retomar(self) -> None:
        """Na subida, acerta a conta do que uma queda deixou no meio, sem rede e sem gerar nada: o gasto aparece
        mesmo que ninguém repita o orçamento."""
        for arquivo in self._orcamentos.glob("o_*.json"):
            try:
                orc = ler_json(arquivo)
                if orc["estado"] in ("aberto", "pronto"):
                    continue
                for ped in orc["pedidos"]:
                    if ped["estado"] in ("enviado", "incerto") and not self._adotar_bruto(orc, ped):
                        self._marcar_incerto(orc, ped)
                if orc["estado"] == "gerando":
                    incerto = any(p["estado"] == "incerto" for p in orc["pedidos"])
                    orc["estado"] = "incerto" if incerto else "falhou"
                    self._salvar(orc)
            except (OSError, ValueError, KeyError, TypeError) as e:
                log.error("narração: não deu para retomar %s (%s)", arquivo.stem, type(e).__name__)

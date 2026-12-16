"""Narração dos comerciais: orçamento, geração e voz guardada, sem cobrar duas vezes.

A ordem de cada pedido é a garantia: gravar `enviado` (com fsync) -> enviar uma vez só -> gravar a resposta como veio
e o gasto (com fsync) -> só então cortar. Um pedido achado em `enviado` sem resposta no disco pode ter sido cobrado:
procura-se a voz no histórico e nunca se reenvia sozinho.

Estados de um pedido: a_enviar -> enviado -> recebido (pago e no disco) -> pago (cortado e guardado);
`incerto` (a resposta se perdeu), `perdido` (paga, mas o áudio guardado não se decodifica; repetir tenta de novo) e `dispensado` (a voz veio por
outro caminho).

Nenhum orçamento paga um texto que outro já pagou (ou talvez) sem que a estimativa dele tenha avisado: `estimar` grava em
`avisados` os pedidos encerrados sem voz que mostrou, e `gerar` recusa diante de qualquer outro.

Não conseguir ler (permissão, disco, arquivos demais abertos) não é o mesmo que estar estragado: a chamada falha sem
marcar nada e sem gastar, e repetir resolve. Só conteúdo inválido isola um arquivo.

Vale para um processo só: a trava é do processo, e dois motores na mesma pasta poderiam pagar o mesmo texto.
"""
import fnmatch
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

from motor.base import ErroDeJob
from motor.eleven import FUSO, Eleven, ErroEleven, Fala, Saldo
from motor.narracao_omni import VozesOmni
from motor.narracao_texto import (Cena, conferir_cenas, cortar_mp3, dividir, duracao_estimada, juntar, palavras,
                                  por_pausas)
from motor.narracao_vozes import (AVISO_OMNIVOICE, ELEVEN, FRASE_AMOSTRA, MODELO_PADRAO, OMNIVOICE, CadastroVozes,
                                  VozNarracao, cliente_valido, da_biblioteca, permitida)

log = logging.getLogger(__name__)

VALIDADE_S = 24 * 3600
SALDO_VALE_S = 60
TENTATIVAS_HISTORICO = 3
ESPERA_HISTORICO_S = 3.0
FOLGA_RELOGIO_S = 120  # entre o nosso relógio e o da ElevenLabs
TEMPO_DO_PEDIDO_S = 180
PAUSA_S = 0.18
PAUSA_FINAL_S = 0.05
TRECHO_MINIMO_S = 0.05
FFPROBE_TIMEOUT_S = 30
FFMPEG_TIMEOUT_S = 60
SOBRA_VELHA_S = 600
_ID_ORCAMENTO = re.compile(r"o_[0-9a-f]{24}")
_PROJETO = re.compile(r"[a-z0-9][a-z0-9_-]{0,99}")
MSG_OMNI_SO_POR_MARCA = "Voz OmniVoice só pelas rotas por marca (/narracao/{cliente}/{projeto})."
CLIENTE_ANTIGO = "cubo"  # antes da marca, tudo era do Cubo: rotas antigas e orçamentos sem `cliente`


class _Parada(Exception):
    """`parar()` foi chamado: larga o que falta, sem erro. Continua na próxima subida."""


class _Passageiro(ErroDeJob):
    """O sistema não deixou ler agora. Nunca conta como "não existe": isso faria pagar de novo."""

    def __init__(self) -> None:
        super().__init__("NARRACAO_FALHOU", "O servidor não conseguiu ler os arquivos da narração agora. Repetir não "
                                            "gasta de novo o que já foi pago. Se continuar, avise quem cuida do "
                                            "servidor.")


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


def _ler_bytes(caminho: Path) -> bytes:
    """`FileNotFoundError` passa; qualquer outra falha de leitura é passageira."""
    try:
        return caminho.read_bytes()
    except FileNotFoundError:
        raise
    except OSError as e:
        log.error("narração: não deu para ler %s (%s)", caminho.stem[:30], type(e).__name__)
    raise _Passageiro


def _ler(caminho: Path) -> dict | None:
    """JSON de um arquivo nosso; None se o conteúdo é inválido. A exceção do json não sai: carrega o roteiro."""
    cru = _ler_bytes(caminho)
    try:
        d = json.loads(cru)
    except (ValueError, RecursionError):
        return None
    return d if isinstance(d, dict) else None


def _existe(caminho: Path) -> bool:
    try:
        os.stat(caminho)
        return True
    except (FileNotFoundError, NotADirectoryError):
        return False
    except OSError as e:
        log.error("narração: não deu para conferir %s (%s)", caminho.name, type(e).__name__)
    raise _Passageiro


def _listar(pasta: Path, padrao: str) -> list[Path]:
    """Como `glob`, que numa falha de leitura devolveria vazio, como se não houvesse nada pendente."""
    try:
        nomes = os.listdir(pasta)
    except (FileNotFoundError, NotADirectoryError):
        return []
    except OSError as e:
        log.error("narração: não deu para listar a pasta %s (%s)", pasta.name, type(e).__name__)
        nomes = None
    if nomes is None:
        raise _Passageiro
    return [pasta / n for n in sorted(nomes) if fnmatch.fnmatchcase(n, padrao)]


def _isolar(caminho: Path) -> None:
    """Tira da frente um arquivo ilegível, sem apagar. O log leva só o nome."""
    try:
        os.replace(caminho, caminho.with_name(caminho.name + ".ruim"))
        log.error("narração: %s/%s está ilegível e foi isolado", caminho.parent.name[:12], caminho.stem)
    except OSError as e:
        log.error("narração: %s está ilegível e não deu para isolar (%s)", caminho.stem, type(e).__name__)


def _voz_da_cena_boa(c: dict) -> bool:
    """A voz guardada na cena (orçamento de antes da voz por cena não tem): o que existe é texto, e a cena OmniVoice
    traz a referência que gera a fala."""
    if not all(isinstance(c[k], str) for k in ("voz", "motor", "voz_id", "modelo", "omni_id", "versao") if k in c):
        return False
    return c.get("motor") != OMNIVOICE or ("omni_id" in c and "versao" in c)


def _orcamento_bom(orc: dict | None, nome: str) -> bool:
    try:
        ids = {c["id"] for c in orc["cenas"]
               if c["chave"] and c["texto"] and c["forcar"] in (True, False) and _voz_da_cena_boa(c)}
        return (orc["id"] == nome and isinstance(orc["criado_em"], (int, float)) and isinstance(orc["escolhas"], dict)
                and len(ids) == len(orc["cenas"])
                and all(isinstance(orc[k], str) for k in ("projeto", "estado", "voz_id", "modelo"))
                and cliente_valido(orc.get("cliente", CLIENTE_ANTIGO))
                and all(p["estado"] and p["n"] and p["texto"] and (p["teto"] or p.get("tipo") == "omni")
                        and set(p["cenas"]) <= ids
                        and "enviado_em" in p and "gasto" in p for p in orc["pedidos"]))
    except (KeyError, TypeError):
        return False


def _rodar_ffmpeg(args: list[str]) -> tuple[int | None, bytes]:
    """(código de saída, mensagens). O código é None se o programa faltou ou passou do tempo."""
    ambiente = {"PATH": os.environ.get("PATH", ""), "HOME": os.environ.get("HOME", "")}
    try:
        r = subprocess.run(["ffmpeg", "-nostdin", "-v", "error", "-y", *args], capture_output=True,
                           timeout=FFMPEG_TIMEOUT_S, env=ambiente)
        return r.returncode, r.stderr
    except (OSError, subprocess.TimeoutExpired):
        return None, b""


def _nao_decodifica(audio: Path) -> bool:
    """Só com a certeza do próprio ffmpeg. Morto por sinal (código negativo, ou 255 no SIGTERM), sem memória, sem
    permissão ou fora do tempo é "não sei", e "não sei" não dá voz por perdida."""
    codigo, mensagens = _rodar_ffmpeg(["-i", str(audio), "-f", "null", "-"])
    return codigo is not None and 0 < codigo < 255 and b"Invalid data found" in mensagens


def _ffmpeg_funciona() -> bool:
    """Corta um áudio feito na hora, pelo mesmo caminho: separa "o ffmpeg quebrou" de "este áudio é ruim"."""
    try:
        with tempfile.TemporaryDirectory(prefix="narracao-") as tmp:
            som, corte, pausa = (Path(tmp) / f"{n}.mp3" for n in ("som", "corte", "pausa"))
            if _rodar_ffmpeg(["-f", "lavfi", "-i", "sine=duration=1", "-c:a", "libmp3lame", str(som)])[0] != 0:
                return False
            cortar_mp3(som, corte, 0.0, 0.5)
            por_pausas(som, pausa, 0.1, 0.1)
            return _duracao(corte) > 0 and _duracao(pausa) > 0
    except (OSError, ErroDeJob):
        return False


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
        self.acordar = threading.Event()  # fim, ou parar(): solta quem espera
        self.parada = False
        self.erro: ErroDeJob | None = None


class Narracao:
    def __init__(self, eleven: Eleven | None, pasta: Path, agora: Callable[[], float] = time.time) -> None:
        self._eleven = eleven
        self._agora = agora
        self._raiz = pasta
        self._orcamentos, self._bruto, self._vozes, self._gastos = (
            pasta / n for n in ("orcamentos", "bruto", "vozes", "gastos"))
        self._cadastro = CadastroVozes(pasta, gravar_json=_gravar_json, gravar_bytes=_gravar_bytes,
                                       acrescentar=_acrescentar)
        self._omni: VozesOmni | None = None  # vozes OmniVoice (`ligar_omni`); sem elas, só as da ElevenLabs
        self._trava = threading.Lock()  # uma geração por vez, no processo inteiro
        self._mutex = threading.Lock()  # a lista de execuções e o sinal de parada
        self._parar = threading.Event()
        self._outros: list[dict] | None = None  # orçamentos lidos nesta geração; só quem tem a trava usa
        self._execucoes: dict[str, _Execucao] = {}
        self._trava_saldo = threading.Lock()
        self._saldo_lido: Saldo | None = None
        self._saldo_em: float | None = None
        if eleven is not None:
            for p in (self._orcamentos, self._bruto, self._vozes, self._gastos):
                p.mkdir(parents=True, exist_ok=True)
            self._cadastro.garantir()  # sem vozes.json: nasce com a Elvis, a voz da tabela fixa de antes
            _fsync_pasta(pasta)
            self._retomar()

    @property
    def ligada(self) -> bool:
        return self._eleven is not None

    @property
    def gerando(self) -> bool:
        with self._mutex:
            return any(not e.fim.is_set() for e in self._execucoes.values())

    def parar(self) -> None:
        """Nenhum envio novo a partir daqui. O pedido no ar termina e é gravado; o resto continua na próxima subida.

        O sinal muda sob o mesmo mutex em que `_passar` o confere antes de cada envio: quando isto volta, ou o
        pedido já tinha passado (é o que está no ar) ou não passa mais. O que já passou pode ainda estar saindo
        quando isto volta: quem chama espera `gerando` ficar falso antes de encerrar o processo."""
        with self._mutex:
            self._parar.set()
            for e in self._execucoes.values():
                e.acordar.set()

    def ligar_omni(self, omni: VozesOmni) -> None:
        """Liga as vozes OmniVoice (o servidor passa o `falar` do motor). Antes disso, só ElevenLabs."""
        self._omni = omni

    def _passar(self) -> None:
        with self._mutex:
            if self._parar.is_set():
                raise _Parada

    def _vivos(self) -> set[str]:
        with self._mutex:
            return {i for i, e in self._execucoes.items() if not e.fim.is_set()}

    # --- entradas públicas -------------------------------------------------------------------------------------

    def estimar(self, projeto: str, cenas: list[Cena], voz: str = "elvis", refazer: list[str] = [],
                inteira: bool = False, *, cliente: str = CLIENTE_ANTIGO) -> dict:
        self._exigir_ligada()
        self._conferir_projeto(projeto, cliente)
        conferir_cenas(cenas)
        if set(refazer) - {c.id for c in cenas}:
            raise ErroDeJob("ENTRADA_INVALIDA", "`refazer` cita uma cena que não está no roteiro.")
        vozes = self._resolver_vozes(cliente, [voz, *(c.voz for c in cenas if c.voz)])
        da_cena = [(c, vozes[c.voz or voz]) for c in cenas]  # a voz da cena vence a do roteiro
        chaves = {c.id: _chave(v.voz_id, v.modelo, c.texto) for c, v in da_cena}
        dono = self._dono(cliente, projeto)
        # Vivo antes OU depois da leitura: só é "encerrado" o que com certeza não mudou enquanto se lia.
        vivos = self._vivos()
        outros = self._ler_orcamentos()
        vivos |= self._vivos()
        indices_ruins = self._indices_ruins(list(chaves.items()))
        itens = []
        for c, v in da_cena:
            chave = chaves[c.id]
            existe = self._guardada(chave, dono, c.id) is not None
            # Só se força o que já existia: dois orçamentos iguais feitos antes da primeira voz são um pedido só.
            forcar = existe and (inteira or c.id in refazer)
            itens.append({"id": c.id, "texto": c.texto, "chave": chave, "forcar": forcar,
                          "situacao": "guardada" if existe and not forcar else "gerar", "creditos_max": 0,
                          **v.na_cena(), "_existe": existe})
        nenhuma = not any(i.pop("_existe") for i in itens)
        faltam = [i for i in itens if i["situacao"] == "gerar"]
        # Tomada (um pedido só, cortado depois) só com uma única voz ElevenLabs no roteiro inteiro.
        uma_voz = len({(i["voz_id"], i["modelo"]) for i in itens}) == 1 and itens[0]["motor"] == ELEVEN
        if faltam and (inteira or nenhuma) and uma_voz:
            pedidos = [self._pedido(1, "tomada", itens, juntar(cenas))]
            for i in itens:
                i["creditos_max"] = len(i["texto"])
        else:
            pedidos = self._pedidos_por_cena(faltam)
        principal = vozes[voz]
        # voz_id/modelo do topo são só reserva para cenas de orçamentos antigos sem voz própria (`_voz_de`).
        orc = {"id": f"o_{secrets.token_hex(12)}", "cliente": cliente, "projeto": projeto, "criado_em": self._agora(),
               "estado": "aberto", "erro": None, "voz": voz, "voz_id": principal.voz_id, "modelo": principal.modelo,
               "inteira": inteira, "cenas": itens, "pedidos": pedidos, "escolhas": {}, "resultado": None,
               "avisados": [], "ruins_avisados": [f.name for f in self._ruins_de([i["chave"] for i in itens])]}
        teto = sum(p["teto"] for p in pedidos)

        gasto, incerto, _ = self._somar(cliente, projeto, outros, vivos)
        avisos = []
        if incerto:
            avisos.append(f"{incerto} créditos podem ter sido cobrados num pedido que ficou sem resposta.")
        for ped in pedidos:
            for outro, p in self._pendentes(orc, ped, outros):
                vivo = outro["id"] in vivos
                if not vivo:
                    orc["avisados"].append([outro["id"], p["n"]])
                avisos.append(self._aviso_de(p, vivo, self._serve(orc, ped, outro, p)))
        if orc["ruins_avisados"]:
            avisos.append("Há orçamento ilegível, isolado no servidor, que pode ser deste texto: ele pode ter uma cobrança "
                          "em aberto que esta estimativa não mostra.")
        avisos += indices_ruins
        saldo = None
        if any(i["motor"] == ELEVEN for i in itens):
            try:
                saldo = self._saldo()
            except ErroEleven:
                avisos.append("Não deu para ler o saldo da ElevenLabs agora.")
        if saldo and teto > saldo.restante:
            avisos.append(f"O saldo ({saldo.restante}) não cobre o teto deste orçamento ({teto}).")
        if any(i["motor"] == OMNIVOICE for i in itens):
            avisos.append(AVISO_OMNIVOICE)
        self._salvar(orc)
        avisos = list(dict.fromkeys(avisos))
        return {"orcamento": orc["id"], "creditos_max": teto,
                "cenas": [{"id": i["id"], "caracteres": len(i["texto"]), "situacao": i["situacao"],
                           "creditos_max": i["creditos_max"], "voz": i["voz"], "motor": i["motor"],
                           "duracao_estimada_s": duracao_estimada(i["texto"])} for i in itens],
                "pedidos": len(pedidos), "saldo": self._saldo_dict(saldo),
                "saldo_depois_min": saldo.restante - teto if saldo else None,
                "gasto_no_projeto": gasto, "avisos": avisos}

    def _resolver_vozes(self, cliente: str, nomes: list[str]) -> dict[str, VozNarracao]:
        """Cada voz pedida, uma vez; a biblioteca OmniVoice é lida no máximo uma vez por estimativa."""
        lida: list[list[dict]] = []

        def omni() -> list[dict]:
            if not lida:
                lida.append(self._omni.listar() if self._omni is not None else [])
            return lida[0]
        return {n: self._cadastro.resolver(n, cliente, omni) for n in dict.fromkeys(nomes)}

    def vozes(self, cliente: str | None) -> dict:
        """As vozes que a marca pode usar na narração, das duas fontes. Sem marca: só as compartilhadas."""
        self._exigir_ligada()
        if cliente is not None and not cliente_valido(cliente):
            raise ErroDeJob("ENTRADA_INVALIDA", "Marca inválida.")
        extra: dict[str, str] = {}
        try:
            omni = self._omni.listar() if self._omni is not None else []
        except ErroDeJob:
            omni = []
            extra["aviso"] = "As vozes OmniVoice não responderam agora; a lista mostra só as da ElevenLabs."
        return {"vozes": [v.publica() for v in self._cadastro.disponiveis(cliente, omni)], **extra}

    def cadastrar_voz(self, voice_id: str, nome: str, dono: str, modelo: str = MODELO_PADRAO) -> dict:
        """Voz nova da ElevenLabs na lista curada: confere o ID na conta, grava e gera a amostra (gasta créditos).
        Repetir o mesmo pedido é seguro: não cadastra de novo e só gera a amostra se ela ainda falta. A trava do
        cadastro cobre o ciclo inteiro, para dois pedidos iguais não pagarem duas amostras. Com outro cadastro em
        andamento (pode levar minutos), recusa na hora com VOZ_OCUPADA em vez de esperar a trava."""
        self._exigir_ligada()
        if not self._cadastro.trava.acquire(blocking=False):
            raise ErroDeJob("VOZ_OCUPADA", "Já há um cadastro de voz em andamento; tente de novo em instantes.")
        try:
            return self._cadastrar(voice_id, nome, dono, modelo)
        finally:
            self._cadastro.trava.release()

    def _cadastrar(self, voice_id: str, nome: str, dono: str, modelo: str) -> dict:
        """Com a trava do cadastro na mão."""
        registro = self._cadastro.achar(voice_id, nome, dono, modelo)
        if registro is None:
            try:
                existe = self._eleven.conferir_voz(voice_id)
            except ErroEleven as e:
                raise ErroDeJob(e.codigo, e.mensagem) from None
            if not existe:
                raise ErroDeJob("ENTRADA_INVALIDA", "A ElevenLabs não achou este voice_id nesta conta. Adicione a "
                                                    "voz em My Voices e tente de novo.")
            registro = self._cadastro.gravar(voice_id, nome, dono, modelo, self._agora())
        creditos = 0
        if not self._cadastro.tem_amostra(registro["slug"]):
            creditos = self._gerar_amostra(registro)
        return {**self._cadastro.por_slug(registro["slug"]).publica(), "creditos_amostra": creditos}

    def _gerar_amostra(self, registro: dict) -> int:
        """Um envio só, sem nova tentativa: repetir o cadastro tenta de novo (no máximo o preço de uma amostra).
        Os créditos são os que a ElevenLabs informou na resposta; sem eles, o teto (a frase inteira), estimado.
        Resposta perdida que pode ter sido cobrada fica anotada como `incerto`, com o teto."""
        teto = len(FRASE_AMOSTRA)

        def gasto(situacao: str, creditos: int, estimado: bool, historico_id: str | None) -> dict:
            return {"em": datetime.fromtimestamp(self._agora(), FUSO).isoformat(), "voz": registro["slug"],
                    "situacao": situacao, "creditos": creditos, "estimado": estimado, "historico_id": historico_id}
        try:
            fala = self._eleven.falar(FRASE_AMOSTRA, registro["voice_id"], registro["modelo"])
        except ErroEleven as e:
            if e.cobrado != "nao":
                try:
                    self._cadastro.anotar_gasto_amostra(gasto("incerto", teto, True, None))
                except Exception as falha:  # noqa: BLE001 - o erro da voz é o que volta; o gasto fica no log
                    log.error("narração: amostra de %s talvez cobrada (até %d créditos) sem a linha de gasto (%s)",
                              registro["slug"], teto, type(falha).__name__)
            raise ErroDeJob(e.codigo, e.mensagem) from None
        finally:
            self._esquecer_saldo()
        creditos, estimado = self._custo({"custo": fala.custo}, {"teto": teto})
        self._cadastro.gravar_amostra(registro["slug"], fala.audio, gasto("pago", creditos, estimado,
                                                                           fala.historico_id))
        return creditos

    def gerar(self, projeto: str, orcamento: str, espera_s: float = 0, *, cliente: str = CLIENTE_ANTIGO,
              so_elevenlabs: bool = False) -> dict:
        """`so_elevenlabs`: pedido pelas rotas antigas (a central antiga não conhece a OmniVoice)."""
        self._exigir_ligada()
        with self._mutex:
            orc = self._abrir(cliente, projeto, orcamento)
            if so_elevenlabs:
                self._recusar_omni(orc)
            execucao = self._execucoes.get(orcamento)
            if execucao is None and orc["estado"] != "pronto":
                # `falhou` sem nada pago nem incerto é como `aberto`: a estimativa envelheceu do mesmo jeito.
                intacto = orc["estado"] == "aberto" or (orc["estado"] == "falhou" and all(
                    p["estado"] in ("a_enviar", "dispensado") and p["gasto"] is None for p in orc["pedidos"]))
                if intacto and self._agora() - orc["criado_em"] > VALIDADE_S:
                    raise ErroDeJob("ORCAMENTO_INVALIDO", "Este orçamento venceu (24 h). Estime de novo.")
                if self._parar.is_set():
                    return {"orcamento": orcamento, "situacao": "gerando"}
                execucao = self._comecar(orcamento)
        if execucao is not None:
            execucao.acordar.wait(max(0.0, espera_s))
            if not execucao.fim.is_set():
                return {"orcamento": orcamento, "situacao": "gerando"}
            # Quem recebe o fim tira a execução da lista. Uma falha sem ninguém esperando fica aqui até ser contada;
            # só o pedido seguinte tenta de novo.
            with self._mutex:
                if self._execucoes.get(orcamento) is execucao:
                    del self._execucoes[orcamento]
            if execucao.parada:
                return {"orcamento": orcamento, "situacao": "gerando"}
            if execucao.erro is not None:
                raise ErroDeJob(execucao.erro.codigo, execucao.erro.mensagem)
            orc = self._abrir(cliente, projeto, orcamento)
        gasto, incerto, resolvido = self._somar_agora(cliente, projeto, pular_sem_leitura=True)
        return {"orcamento": orcamento, "situacao": "pronto", **orc["resultado"],
                "gasto_no_projeto": gasto, "gasto_incerto": incerto + resolvido, "saldo": self._saldo_ou_nada(),
                "cenas": [{"id": c["id"], "dur": self._versao(c["chave"], orc["escolhas"][c["id"]])["dur"]}
                          for c in orc["cenas"]]}

    def _comecar(self, orcamento: str) -> _Execucao:
        """Com o mutex na mão."""
        execucao = self._execucoes[orcamento] = _Execucao()
        # Não é daemon: num desligamento normal, a voz que está sendo paga ainda chega ao disco.
        try:
            threading.Thread(target=self._rodar, args=(orcamento, execucao), name="narracao").start()
            return execucao
        except RuntimeError:
            del self._execucoes[orcamento]
        raise ErroDeJob("NARRACAO_FALHOU", "Não deu para começar a geração agora. Nada foi enviado; tente de novo.")

    def pacote(self, projeto: str, orcamento: str, *, cliente: str = CLIENTE_ANTIGO,
               so_elevenlabs: bool = False) -> list[dict]:
        orc = self._abrir(cliente, projeto, orcamento)
        if so_elevenlabs:
            self._recusar_omni(orc)
        if orc["estado"] != "pronto":
            raise ErroDeJob("ORCAMENTO_INVALIDO", "A voz deste orçamento ainda não está pronta.")
        saida = []
        for c in orc["cenas"]:
            versao = orc["escolhas"][c["id"]]
            v = self._versao(c["chave"], versao)
            try:
                mp3 = _ler_bytes(self._vozes / c["chave"] / f"{versao}.mp3")
            except FileNotFoundError:
                mp3 = None
            if mp3 is None:
                raise self._sumiu(c["id"])
            saida.append({"id": c["id"], "dur": v["dur"], "texto": c["texto"], "palavras": v["palavras"],
                          "arquivo": f"{c['id']}-{versao}.mp3",
                          "mp3": mp3})
        return saida

    def conta(self, projeto: str, *, cliente: str = CLIENTE_ANTIGO) -> dict:
        self._conferir_projeto(projeto, cliente)
        gasto, incerto, resolvido = self._somar_agora(cliente, projeto)
        return {"gasto_no_projeto": gasto, "gasto_incerto": incerto + resolvido, "saldo": self._saldo_ou_nada()}

    # --- orçamento ---------------------------------------------------------------------------------------------

    @staticmethod
    def _recusar_omni(orc: dict) -> None:
        if any(c.get("motor") == OMNIVOICE for c in orc["cenas"]):
            raise ErroDeJob("ENTRADA_INVALIDA", MSG_OMNI_SO_POR_MARCA)

    def _exigir_ligada(self) -> None:
        if self._eleven is None:
            raise ErroDeJob("NARRACAO_DESLIGADA", "A voz da ElevenLabs não está ligada: falta a chave no servidor.")

    @staticmethod
    def _conferir_projeto(projeto: str, cliente: str = CLIENTE_ANTIGO) -> None:
        if not isinstance(projeto, str) or not _PROJETO.fullmatch(projeto):
            raise ErroDeJob("ENTRADA_INVALIDA", "Nome de projeto inválido.")
        if not cliente_valido(cliente):
            raise ErroDeJob("ENTRADA_INVALIDA", "Marca inválida.")

    def _abrir(self, cliente: str, projeto: str, orcamento: str) -> dict:
        invalido = ErroDeJob("ORCAMENTO_INVALIDO", "Orçamento não encontrado neste projeto. Estime de novo.")
        if not isinstance(orcamento, str) or not _ID_ORCAMENTO.fullmatch(orcamento):
            raise invalido
        caminho = self._orcamentos / f"{orcamento}.json"
        try:
            orc = _ler(caminho)
        except FileNotFoundError:
            raise invalido from None
        if not _orcamento_bom(orc, orcamento):
            _isolar(caminho)
            raise invalido
        if (self._cliente_de(orc), orc["projeto"]) != (cliente, projeto):
            raise invalido
        return orc

    def _salvar(self, orc: dict) -> None:
        _gravar_json(self._orcamentos / f"{orc['id']}.json", orc)

    def _ler_orcamentos(self, pular_sem_leitura: bool = False) -> list[dict]:
        """Todos, uma vez por chamada. Isola os de conteúdo inválido e apaga os `aberto` vencidos, que nunca gastaram.
        Um que não se deixa ler para tudo: pode ser justamente o que já pagou este texto."""
        lidos = []
        vivos = self._vivos()
        for caminho in _listar(self._orcamentos, "o_*.json"):
            try:
                orc = _ler(caminho)
            except FileNotFoundError:
                continue
            except _Passageiro:
                if pular_sem_leitura:
                    log.warning("narração: seguindo sem conferir %s", caminho.stem)
                    continue
                raise
            if not _orcamento_bom(orc, caminho.stem):
                _isolar(caminho)
            elif (orc["estado"] == "aberto" and orc["id"] not in vivos
                    and self._agora() - orc["criado_em"] > VALIDADE_S + 3600):
                caminho.unlink(missing_ok=True)
            else:
                lidos.append(orc)
        return lidos

    def _ruins_de(self, chaves: list[str], menos: list[str] = []) -> list[Path]:
        """Orçamentos isolados que podem ser destes textos: trazem uma destas chaves, ou não deixam saber quais têm."""
        achados = []
        for f in _listar(self._orcamentos, "o_*.json.ruim"):
            if f.name in menos:
                continue
            try:
                cru = _ler_bytes(f)
            except FileNotFoundError:
                continue
            except _Passageiro:
                cru = b""
            # As cenas vêm antes dos pedidos no arquivo: com todas elas inteiras, dá para confiar na lista de chaves.
            legiveis = len(re.findall(rb'"chave": "[0-9a-f]{64}"', cru))
            inteiro = legiveis > 0 and legiveis == cru.count(b'"forcar"') and b'"pedidos"' in cru and b"\0" not in cru
            if not inteiro or any(c.encode() in cru for c in chaves):
                achados.append(f)
        return achados

    @staticmethod
    def _pedido(n: int, tipo: str, cenas: list[dict], texto: str) -> dict:
        """`omni` não custa crédito: teto 0, e `gasto` fica None para sempre."""
        return {"n": n, "tipo": tipo, "cenas": [c["id"] for c in cenas], "texto": texto,
                "teto": 0 if tipo == "omni" else len(texto),
                "estado": "a_enviar", "enviado_em": None, "gasto": None, "gasto_estimado": False}

    def _pedidos_por_cena(self, faltam: list[dict]) -> list[dict]:
        """Um pedido por texto e voz: duas cenas com a mesma fala na mesma voz dividem a mesma voz guardada."""
        por_chave: dict[str, list[dict]] = {}
        for c in faltam:
            por_chave.setdefault(c["chave"], []).append(c)
        pedidos = []
        for n, grupo in enumerate(por_chave.values(), 1):
            omni = grupo[0].get("motor") == OMNIVOICE
            if not omni:
                grupo[0]["creditos_max"] = len(grupo[0]["texto"])
            pedidos.append(self._pedido(n, "omni" if omni else "cena", grupo, grupo[0]["texto"]))
        return pedidos

    @staticmethod
    def _cenas_do(orc: dict, ped: dict) -> list[dict]:
        por_id = {c["id"]: c for c in orc["cenas"]}
        return [por_id[i] for i in ped["cenas"]]

    @staticmethod
    def _cliente_de(orc: dict) -> str:
        return orc.get("cliente", CLIENTE_ANTIGO)

    @staticmethod
    def _dono(cliente: str, projeto: str) -> str:
        """Quem usa uma voz guardada, no índice: o Cubo como sempre foi; outra marca com o prefixo dela."""
        return projeto if cliente == CLIENTE_ANTIGO else f"{cliente}/{projeto}"

    def _dono_de(self, orc: dict) -> str:
        return self._dono(self._cliente_de(orc), orc["projeto"])

    @staticmethod
    def _voz_de(orc: dict, cena: dict) -> tuple[str, str]:
        return cena.get("voz_id", orc["voz_id"]), cena.get("modelo", orc["modelo"])

    def _voz_do_pedido(self, orc: dict, ped: dict) -> tuple[str, str]:
        return self._voz_de(orc, self._cenas_do(orc, ped)[0])

    # --- vozes guardadas ---------------------------------------------------------------------------------------

    def _indice(self, chave: str) -> dict:
        """O índice da voz. Ilegível, é isolado e se refaz dos arquivos de cada versão, sem gastar."""
        caminho = self._vozes / chave / "indice.json"
        try:
            ind = _ler(caminho)
            if ind is not None and isinstance(ind.get("versoes"), dict) and isinstance(ind.get("projetos"), dict):
                return ind
            _isolar(caminho)
        except FileNotFoundError:
            pass
        versoes = {}
        for f in _listar(self._vozes / chave, "????????.json"):
            try:
                v = _ler(f)
            except FileNotFoundError:
                continue
            if v is not None and {"dur", "texto", "palavras", "em"} <= v.keys():
                versoes[f.stem] = v
        return {"atual": max(versoes, key=lambda v: versoes[v]["em"], default=None), "versoes": versoes,
                "projetos": {}}

    def _indices_ruins(self, chaves: list[tuple[str, str]]) -> list[str]:
        avisos = []
        for cena, chave in chaves:
            ruim = self._vozes / chave / "indice.json.ruim"
            antes = _existe(ruim)
            vazio = not self._indice(chave)["versoes"]
            agora = _existe(ruim)
            if agora and vazio:
                avisos.append(f'A voz guardada da cena "{cena}" ficou ilegível no servidor e terá de ser gerada de novo.')
            elif agora and not antes:
                avisos.append(f'O índice da voz da cena "{cena}" estava ilegível e foi refeito, sem gastar.')
        return avisos

    def _guardada(self, chave: str, dono: str, cena: str) -> str | None:
        """Versão que esta cena usa: a que o projeto (da marca) já tem, senão a atual do texto."""
        ind = self._indice(chave)
        for v in (ind["projetos"].get(f"{dono}/{cena}"), ind.get("atual")):
            if v in ind["versoes"] and _existe(self._vozes / chave / f"{v}.mp3"):
                return v
        return None

    def _versao(self, chave: str, versao: str) -> dict:
        v = self._indice(chave)["versoes"].get(versao)
        if v is None:
            raise self._sumiu()
        return v

    @staticmethod
    def _sumiu(cena: str | None = None) -> ErroDeJob:
        qual = f' da cena "{cena}"' if cena else ""
        return ErroDeJob("ORCAMENTO_INVALIDO", f"A voz guardada{qual} não está mais aqui. Estime de novo.")

    def _guardar_voz(self, chave: str, mp3: bytes, dur: float, tempos: list[dict] | None, texto: str) -> str:
        pasta = self._vozes / chave
        if not pasta.exists():
            pasta.mkdir()
            _fsync_pasta(self._vozes)
        versao = hashlib.sha256(mp3).hexdigest()[:8]
        dados = {"dur": dur, "texto": texto, "palavras": tempos, "em": self._agora()}
        _gravar_bytes(pasta / f"{versao}.mp3", mp3)
        _gravar_json(pasta / f"{versao}.json", dados)  # o índice se refaz daqui se estragar
        ind = self._indice(chave)
        ind["versoes"][versao] = dados
        ind["atual"] = versao
        _gravar_json(pasta / "indice.json", ind)
        return versao

    # --- gasto e saldo -----------------------------------------------------------------------------------------

    def _arquivo_gastos(self, cliente: str, projeto: str) -> Path:
        """Os do Cubo ficam onde sempre ficaram (gastos/<projeto>.jsonl); os de outra marca, em gastos/<marca>/."""
        if cliente == CLIENTE_ANTIGO:
            return self._gastos / f"{projeto}.jsonl"
        return self._gastos / cliente / f"{projeto}.jsonl"

    def _linhas(self, cliente: str, projeto: str) -> dict[tuple[str, int], dict]:
        return self._linhas_do(self._arquivo_gastos(cliente, projeto))

    def _linhas_do(self, caminho: Path) -> dict[tuple[str, int], dict]:
        """Última linha de cada pedido: um incerto que depois foi achado passa a valer como pago."""
        linhas: dict[tuple[str, int], dict] = {}
        try:
            texto = _ler_bytes(caminho).decode("utf-8", "replace")
        except FileNotFoundError:
            return linhas
        for crua in texto.splitlines():
            try:
                d = json.loads(crua)
                if isinstance(d["creditos"], int) and d["situacao"]:
                    linhas[(d["orcamento"], d["n"])] = d
            except (ValueError, KeyError, TypeError):
                continue  # linha cortada por uma queda; `_retomar` a refaz a partir do bruto
        return linhas

    def _somar(self, cliente: str, projeto: str, orcs: list[dict], vivos: set[str]) -> tuple[int, int, int]:
        """(gasto, incerto, resolvido). Resolvido é o pedido sem resposta cuja voz veio por outro: não pede mais nada
        de ninguém, então não vira aviso, mas pode ter sido cobrado e continua na conta como incerto. Além das linhas, conta o pedido que parou em `enviado` e não chegou a ser registrado
        (disco cheio depois da resposta): ninguém está cuidando dele, então já é incerto."""
        linhas = self._linhas(cliente, projeto)
        gasto, incerto, resolvido = (sum(d["creditos"] for d in linhas.values() if d["situacao"] == s)
                                     for s in ("pago", "incerto", "resolvido"))
        for orc in orcs:
            if (self._cliente_de(orc), orc["projeto"]) != (cliente, projeto) or orc["id"] in vivos:
                continue
            for ped in orc["pedidos"]:
                if ped["estado"] == "enviado" and (orc["id"], ped["n"]) not in linhas:
                    bruto = self._ler_bruto(orc, ped)
                    if bruto is None:
                        incerto += ped["teto"]
                    else:
                        gasto += self._custo(bruto, ped)[0]
        return gasto, incerto, resolvido

    def _somar_agora(self, cliente: str, projeto: str, pular_sem_leitura: bool = False) -> tuple[int, int, int]:
        """`pular_sem_leitura` é só para entregar uma voz já pronta: um arquivo alheio não pode prendê-la. A soma vira o
        que está registrado em `gastos/`, e o log diz o que faltou conferir. `conta` não pula: erra em vez de mostrar
        menos do que foi cobrado."""
        vivos = self._vivos()
        orcs = self._ler_orcamentos(pular_sem_leitura)
        return self._somar(cliente, projeto, orcs, vivos | self._vivos())

    def _registrar(self, orc: dict, ped: dict, situacao: str, creditos: int, estimado: bool,
                   historico_id: str | None) -> None:
        caminho = self._arquivo_gastos(self._cliente_de(orc), orc["projeto"])
        antes = self._linhas_do(caminho).get((orc["id"], ped["n"]))
        if antes and (antes["situacao"] == "pago" or antes["situacao"] == situacao):
            return
        if caminho.parent != self._gastos and not _existe(caminho.parent):
            caminho.parent.mkdir(exist_ok=True)
            _fsync_pasta(self._gastos)
        _acrescentar(caminho, {
            "em": datetime.fromtimestamp(self._agora(), FUSO).isoformat(), "orcamento": orc["id"], "n": ped["n"],
            "situacao": situacao, "creditos": creditos, "estimado": estimado, "historico_id": historico_id,
            "cenas": ped["cenas"]})

    def _ids_usados(self) -> set[str]:
        arquivos = _listar(self._gastos, "*.jsonl")
        for sub in _listar(self._gastos, "*"):
            # Sem `is_dir()`, que engoliria a falha de leitura: `_listar` devolve [] para um arquivo e falha fechado
            # (sem leitura não é "não existe": os ids de uma marca não podem sumir em silêncio).
            if not sub.name.endswith(".jsonl"):
                arquivos += _listar(sub, "*.jsonl")
        return {d["historico_id"] for f in arquivos for d in self._linhas_do(f).values() if d.get("historico_id")}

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
                self._passar()
                caminho = self._orcamentos / f"{orcamento}.json"
                orc = _ler(caminho)
                if not _orcamento_bom(orc, orcamento):
                    _isolar(caminho)
                    raise ErroDeJob("ORCAMENTO_INVALIDO", "Orçamento ilegível. Estime de novo.")
                if orc["estado"] != "pronto":
                    try:
                        self._processar(orc)
                    finally:
                        self._outros = None
        except _Parada:
            execucao.parada = True
        except ErroDeJob as e:
            execucao.erro = e
        except BaseException as e:  # noqa: BLE001 - quem espera precisa de uma resposta
            # Só o tipo: a mensagem de uma exceção qualquer poderia trazer o texto do roteiro.
            log.error("narração %s: falha interna (%s)", orcamento, type(e).__name__)
            execucao.erro = ErroDeJob("NARRACAO_FALHOU", "A narração falhou por um erro interno. Repetir o mesmo "
                                                         "orçamento não paga de novo o que já foi gerado.")
        finally:
            execucao.fim.set()
            execucao.acordar.set()

    def _processar(self, orc: dict) -> None:
        try:
            orc["estado"], orc["erro"] = "gerando", None
            self._salvar(orc)
            self._replanejar(orc)
            biblioteca: list[list[dict]] = []  # a biblioteca OmniVoice, lida no primeiro pedido omni
            for ped in orc["pedidos"]:
                if ped["tipo"] == "omni":
                    if ped["estado"] == "a_enviar":
                        self._gerar_omni(orc, ped, biblioteca)
                    continue
                if ped["estado"] in ("enviado", "incerto"):
                    self._recuperar(orc, ped)
                if ped["estado"] == "a_enviar":
                    self._enviar(orc, ped)
                if ped["estado"] in ("recebido", "perdido"):
                    self._cortar(orc, ped)  # mesmo depois de parar(): leva segundos e não gasta
                if ped["estado"] == "dispensado" and ped.get("a_confirmar"):
                    self._confirmar_custo(orc, ped)
            self._concluir(orc)
        except _Parada:
            raise  # no disco segue `gerando`, que a próxima subida retoma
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
            if ped["estado"] == "a_enviar" and ped["tipo"] != "omni":  # OmniVoice não paga: não há pendente
                self._aproveitar_pendentes(orc, ped)
        prontas = {c["id"]: v for c in orc["cenas"] if not c["forcar"]
                   and (v := self._guardada(c["chave"], self._dono_de(orc), c["id"]))}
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
                raise self._sumiu(c["id"])
            orc["escolhas"][c["id"]] = prontas[c["id"]]
        self._salvar(orc)

    def _pendentes(self, orc: dict, ped: dict, outros: list[dict]) -> Iterator[tuple[dict, dict]]:
        """Pedidos de mesmo texto e mesma voz, de qualquer projeto, que gastaram (ou talvez) e não viraram voz
        guardada."""
        voz = self._voz_do_pedido(orc, ped)
        for outro in outros:
            if outro["id"] == orc["id"]:
                continue
            for p in outro["pedidos"]:
                if (p["estado"] in ("enviado", "incerto", "recebido", "perdido") and p["texto"] == ped["texto"]
                        and self._voz_do_pedido(outro, p) == voz):
                    yield outro, p

    def _serve(self, orc: dict, ped: dict, outro: dict, p: dict) -> bool:
        """Se a voz de `p`, quando aparecer, atende `ped`. Para `refazer`, só outra regravação da mesma cena: a voz
        que a pessoa já ouviu e recusou não serve."""
        cenas, dele = self._cenas_do(orc, ped), self._cenas_do(outro, p)
        if [c["chave"] for c in cenas] != [c["chave"] for c in dele]:
            return False
        return not any(c["forcar"] for c in cenas) or (
            self._dono_de(outro) == self._dono_de(orc) and p["cenas"] == ped["cenas"] and any(c["forcar"] for c in dele))

    @staticmethod
    def _aviso_de(p: dict, vivo: bool, serve: bool) -> str:
        if vivo:
            return ("Um pedido com este mesmo texto está em andamento. Espere ele terminar e estime de novo: se ele não "
                    "der voz, este orçamento será recusado.")
        if p["estado"] == "recebido":
            return ("Já há uma voz paga deste texto que não pôde ser cortada. " +
                    ("Gerar este orçamento tenta aproveitá-la antes de gastar; se não der para aproveitar, paga de novo."
                     if serve else
                     "Ela não serve para este pedido, que gasta à parte."))
        if p["estado"] == "perdido":
            return ("Uma voz já paga deste texto se estragou no servidor. " +
                    ("Gerar este orçamento tenta usá-la mais uma vez; se não der, paga de novo." if serve else
                     "Gerar este orçamento paga de novo."))
        recusada = (" A última busca no histórico foi recusada (CHAVE_RECUSADA): a chave não tem essa permissão."
                    if p.get("busca_recusada") else "")
        return (f"Um pedido com este mesmo texto ficou sem resposta e pode ter sido cobrado (até {p['teto']} créditos). " +
                ("Gerar procura essa voz antes; se não achar, paga de novo." if serve else
                 "Gerar este orçamento paga de novo.") + recusada)

    def _aproveitar_pendentes(self, orc: dict, ped: dict) -> None:
        """Antes de pagar um texto: aproveita o que já foi pago por ele e recusa o que a estimativa não avisou."""
        if self._outros is None:
            self._outros = [o for o in self._ler_orcamentos() if o["id"] != orc["id"]]
        cenas = self._cenas_do(orc, ped)
        forcado = any(c["forcar"] for c in cenas)
        if ped.get("herda") and self._herdar(orc, ped):
            return
        avisados = {tuple(a) for a in orc.get("avisados", [])}
        for outro, p in self._pendentes(orc, ped, self._outros):
            if not forcado and all(self._guardada(c["chave"], self._dono_de(orc), c["id"]) for c in cenas):
                return
            self._passar()
            codigo = "VOZ_INCERTA" if p["estado"] in ("enviado", "incerto") else "TEMPOS_INESPERADOS"
            if self._serve(orc, ped, outro, p):
                if forcado:
                    # Antes de cortar: numa queda logo depois, é por aqui que se acha a voz já paga.
                    ped["herda"] = [outro["id"], p["n"]]
                    self._salvar(orc)
                try:
                    if p["estado"] in ("enviado", "incerto"):
                        self._recuperar(outro, p)
                    if p["estado"] in ("recebido", "perdido"):
                        self._cortar(outro, p)
                except ErroDeJob as e:
                    # Só estas duas dizem que a voz não vem. No resto (corte sem funcionar, leitura que falhou), pagar
                    # agora seria pagar outra voz por cima de uma boa.
                    if e.codigo not in ("VOZ_INCERTA", "TEMPOS_INESPERADOS"):
                        raise
                    codigo = e.codigo
                if p["estado"] in ("pago", "dispensado"):
                    if forcado:
                        self._herdar(orc, ped)
                        return
                    continue
            if (outro["id"], p["n"]) not in avisados:
                raise ErroDeJob(codigo, "Um pedido com este mesmo texto já foi ou pode ter sido cobrado e não deu voz, e "
                                        "a estimativa deste orçamento não avisou disso. Estime de novo para decidir.")
        if not forcado and all(self._guardada(c["chave"], self._dono_de(orc), c["id"]) for c in cenas):
            return
        if self._ruins_de([c["chave"] for c in cenas], orc.get("ruins_avisados", [])):
            raise ErroDeJob("VOZ_INCERTA", "Um orçamento que pode ser deste mesmo texto ficou ilegível e pode ter sido "
                                           "cobrado. Estime de novo para decidir.")

    def _herdar(self, orc: dict, ped: dict) -> bool:
        """Dá a `ped` a regravação que outro orçamento pagou e este aproveitou."""
        for outro in self._outros or []:
            for p in outro["pedidos"]:
                if [outro["id"], p["n"]] == ped["herda"] and p["estado"] in ("pago", "dispensado"):
                    orc["escolhas"].update({i: outro["escolhas"][i] for i in ped["cenas"]})
                    ped["estado"] = "dispensado"
                    self._salvar(orc)
                    return True
        return False

    def _encerrar_pendentes(self, orc: dict, ped: dict) -> None:
        """A voz saiu por este pedido: os iguais que ficaram sem voz passam a usá-la e deixam de ser pendência."""
        if self._outros is None:
            self._outros = [o for o in self._ler_orcamentos() if o["id"] != orc["id"]]
        chaves = [c["chave"] for c in self._cenas_do(orc, ped)]
        for outro, p in self._pendentes(orc, ped, self._outros):
            if [c["chave"] for c in self._cenas_do(outro, p)] != chaves:
                continue
            if p["estado"] == "enviado" and self._adotar_bruto(outro, p):
                continue  # pago e no disco: não é incerto; o próprio orçamento termina
            if p["estado"] in ("enviado", "incerto"):
                self._registrar(outro, p, "resolvido", p["teto"], True, None)
                p["a_confirmar"] = True
            outro["escolhas"].update({dele: orc["escolhas"][meu] for dele, meu in zip(p["cenas"], ped["cenas"])})
            p["estado"] = "dispensado"
            self._salvar(outro)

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
        self._passar()
        ped["estado"], ped["enviado_em"] = "enviado", self._agora()
        try:
            self._salvar(orc)
        except Exception:
            ped["estado"], ped["enviado_em"] = "a_enviar", None
            raise
        try:
            # Um envio só, sem nova tentativa. A resposta vai para o disco antes de qualquer outra coisa.
            self._receber(orc, ped, self._eleven.falar(ped["texto"], *self._voz_do_pedido(orc, ped)))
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

    def _gerar_omni(self, orc: dict, ped: dict, biblioteca: list[list[dict]]) -> None:
        """Cena OmniVoice: não gasta crédito. A fala sai pelo `falar` do motor e fica guardada como as pagas, mas sem
        tempos: quem alinha palavra a palavra é a central (motor de transcrição)."""
        if self._omni is None:
            raise ErroDeJob("OMNIVOICE_INDISPONIVEL", "As vozes OmniVoice não estão ligadas neste motor.")
        cenas = self._cenas_do(orc, ped)
        c, cliente = cenas[0], self._cliente_de(orc)
        if not biblioteca:  # uma leitura por geração, não uma por pedido
            biblioteca.append(self._omni.listar())
        # A mesma regra do estimar: dono pelo grupo do voz_id (`permitida`), não pelo campo `cliente` da biblioteca.
        atual = next((vz for vz in map(da_biblioteca, biblioteca[0])
                      if vz is not None and vz.omni_id == c["omni_id"] and permitida(vz, cliente)), None)
        if atual is None:
            posicao = next(i for i, x in enumerate(orc["cenas"], 1) if x["id"] == c["id"])
            raise ErroDeJob("VOZ_INVALIDA", f"A voz OmniVoice da cena {posicao} do roteiro não está mais disponível "
                                            "para esta marca. Estime de novo.")
        # Refazer pede outra semente: a mesma daria o mesmo áudio.
        semente = len(self._indice(c["chave"])["versoes"]) if c["forcar"] else 0
        self._passar()
        mp3 = self._omni.falar({"nome": atual.nome, "voz_id": c["omni_id"], "versao": c["versao"]}, cliente,
                               ped["texto"], semente, self._esperar)
        with tempfile.TemporaryDirectory(prefix="narracao-") as tmp:
            alvo = Path(tmp) / "omni.mp3"
            alvo.write_bytes(mp3)
            dur = _duracao(alvo)
        versao = self._guardar_voz(c["chave"], mp3, dur, None, ped["texto"])
        for cena in cenas:
            orc["escolhas"][cena["id"]] = versao
        ped["estado"] = "pago"  # pronta e guardada; `gasto` fica None: não custou crédito
        self._salvar(orc)

    def _esperar(self, segundos: float) -> None:
        """Espera de quem aguarda a vez (fala OmniVoice): `parar()` interrompe."""
        if self._parar.wait(segundos):
            raise _Parada

    def _arquivos_do_bruto(self, orc: dict, ped: dict) -> tuple[Path, Path]:
        nome = f"{orc['id']}-{ped['n']}"
        return self._bruto / f"{nome}.mp3", self._bruto / f"{nome}.json"

    def _receber(self, orc: dict, ped: dict, fala: Fala) -> None:
        """Passo 5: a resposta como veio. O JSON vai por último e é ele que diz que o bruto está completo."""
        self._guardar_bruto(orc, ped, fala)
        self._adotar_bruto(orc, ped)

    def _guardar_bruto(self, orc: dict, ped: dict, fala: Fala) -> None:
        mp3, dados = self._arquivos_do_bruto(orc, ped)
        _gravar_bytes(mp3, fala.audio)
        _gravar_json(dados, {"alinhamento": fala.alinhamento, "custo": fala.custo, "historico_id": fala.historico_id,
                             "recebido_em": self._agora()})

    def _ler_bruto(self, orc: dict, ped: dict) -> dict | None:
        """Os dados da resposta guardada, ou None se ela não está inteira no disco."""
        mp3, dados = self._arquivos_do_bruto(orc, ped)
        try:
            d = _ler(dados) if _existe(mp3) else None
        except FileNotFoundError:
            return None
        return d if d is not None and {"alinhamento", "custo", "historico_id"} <= d.keys() else None

    @staticmethod
    def _custo(bruto: dict, ped: dict) -> tuple[int, bool]:
        """(créditos, estimado): sem o custo na resposta, vale o teto do pedido."""
        custo = bruto["custo"]
        return (custo, False) if isinstance(custo, int) and custo >= 0 else (ped["teto"], True)

    def _adotar_bruto(self, orc: dict, ped: dict) -> bool:
        """Se a resposta está no disco, registra o gasto e marca `recebido`. Pode repetir sem somar de novo."""
        d = self._ler_bruto(orc, ped)
        if d is None:
            return False
        creditos, estimado = self._custo(d, ped)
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
        vozes = {c["id"]: self._guardada(c["chave"], self._dono_de(orc), c["id"]) for c in cenas}
        if all(vozes.values()) and not any(c["forcar"] for c in cenas):
            # A mesma fala já foi gerada por outro orçamento:
            orc["escolhas"].update(vozes)
            self._registrar(orc, ped, "resolvido", ped["teto"], True, None)
            ped["estado"], ped["a_confirmar"] = "dispensado", True
            self._salvar(orc)
            return
        self._procurar(orc, ped)

    def _procurar(self, orc: dict, ped: dict) -> None:
        recusada = False
        procura = self._o_que_procurar(orc, ped)
        for tentativa in range(TENTATIVAS_HISTORICO):
            if tentativa and self._parar.wait(ESPERA_HISTORICO_S):
                raise _Parada
            try:
                fala = self._buscar_nova(orc, ped, *procura)
            except ErroEleven:
                recusada = True
                break
            if fala is not None:
                self._receber(orc, ped, fala)
                self._esquecer_saldo()
                return
        if ped.get("busca_recusada", False) != recusada:
            ped["busca_recusada"] = recusada
            self._salvar(orc)
        faltam = any(p["estado"] == "a_enviar" for p in orc["pedidos"])
        raise ErroDeJob("VOZ_INCERTA", (
            "A resposta da ElevenLabs se perdeu e " +
            ("a busca no histórico foi recusada (CHAVE_RECUSADA). " if recusada else "a voz não apareceu no histórico. ") +
            f"Até {ped['teto']} créditos podem ter sido cobrados. " +
            ("Repetir este orçamento procura de novo, sem reenviar este pedido; se a voz aparecer, os que faltam seguem, "
             "dentro do teto aprovado." if faltam else "Repetir este orçamento só procura de novo, não gasta.")))

    def _confirmar_custo(self, orc: dict, ped: dict) -> None:
        """A voz deste pedido já veio por outro; falta saber se ele foi cobrado. Uma busca só, e sem trocar a voz: se
        não achar, o teto segue como incerto na conta."""
        try:
            fala = self._buscar_nova(orc, ped, *self._o_que_procurar(orc, ped))
        except ErroEleven:
            return
        if fala is None:
            return
        self._guardar_bruto(orc, ped, fala)
        ped["gasto"], ped["gasto_estimado"] = self._custo({"custo": fala.custo}, ped)
        self._registrar(orc, ped, "pago", ped["gasto"], ped["gasto_estimado"], fala.historico_id)
        ped["a_confirmar"] = False
        self._salvar(orc)

    def _o_que_procurar(self, orc: dict, ped: dict) -> tuple[int, int, set[str], set[str]]:
        """(desde, até, ids já usados, áudios já guardados)."""
        enviado = int(ped["enviado_em"])
        return (enviado - FOLGA_RELOGIO_S, enviado + TEMPO_DO_PEDIDO_S + FOLGA_RELOGIO_S, self._ids_usados(),
                self._audios_guardados(orc, ped))

    def _buscar_nova(self, orc: dict, ped: dict, desde: int, ate: int, usados: set[str],
                     conhecidos: set[str]) -> Fala | None:
        """A gravação do histórico que ainda não temos. A resposta normal pode vir sem o id do histórico, então uma
        gravação anterior de mesmo texto só se reconhece pelo áudio."""
        while True:
            fala = self._eleven.procurar(ped["texto"], *self._voz_do_pedido(orc, ped), desde, usados, ate=ate)
            if fala is None or hashlib.sha256(fala.audio).hexdigest() not in conhecidos:
                return fala
            if fala.historico_id is None or fala.historico_id in usados:
                return None
            usados.add(fala.historico_id)

    def _audios_guardados(self, orc: dict, ped: dict) -> set[str]:
        meu = self._arquivos_do_bruto(orc, ped)[0]
        hashes = set()
        for f in _listar(self._bruto, "*.mp3"):
            if f != meu:
                try:
                    hashes.add(hashlib.sha256(_ler_bytes(f)).hexdigest())
                except FileNotFoundError:
                    continue
        return hashes

    @staticmethod
    def _erro_perdido() -> ErroDeJob:
        return ErroDeJob("TEMPOS_INESPERADOS", "A voz foi paga, mas o áudio guardado não pode ser usado. Repetir tenta "
                                               "usá-lo de novo, sem gastar. Estime de novo para gerar outra voz: a "
                                               "estimativa avisa, e gerar paga outra vez.")

    def _cortar(self, orc: dict, ped: dict) -> None:
        """Passo 6: corta tudo antes de guardar qualquer cena. Se falhar, repetir refaz só isto."""
        bruto = self._ler_bruto(orc, ped)
        feitas = None
        erro: ErroDeJob | None = None
        if bruto is not None:
            try:
                feitas = self._fatiar(orc, ped, bruto["alinhamento"])
            except ErroDeJob as e:
                erro = e
            if erro is not None:
                # Perdido é só o áudio que não se decodifica, e com o ffmpeg indo bem. Se decodifica e não corta, é
                # falha do corte: bloqueia e repete, nunca paga outra voz.
                if (erro.codigo != "FFMPEG_FALHOU" or not _nao_decodifica(self._arquivos_do_bruto(orc, ped)[0])
                        or not _ffmpeg_funciona()):
                    raise erro
        if feitas is None:
            ped["estado"] = "perdido"
            self._salvar(orc)
            log.error("narração %s: o bruto do pedido %s não se lê mais", orc["id"], ped["n"])
            raise self._erro_perdido()
        for donas, audio, dur, tempos in feitas:
            versao = self._guardar_voz(donas[0]["chave"], audio, dur, tempos, donas[0]["texto"])
            for c in donas:
                orc["escolhas"][c["id"]] = versao
        self._encerrar_pendentes(orc, ped)
        ped["estado"] = "pago"
        self._salvar(orc)

    @staticmethod
    def _conferir_trecho(cena: dict, dur: float) -> None:
        """Tempos colados dão um trecho que o ffmpeg não corta. O defeito é da resposta, não do corte: repetir nunca
        resolveria, e como falha do ffmpeg o texto ficaria preso para sempre."""
        if dur < TRECHO_MINIMO_S:
            raise ErroDeJob("TEMPOS_INESPERADOS", f'A voz veio com tempos que não separam a cena "{cena["id"]}". O áudio '
                                                  "está guardado. Estime de novo: a estimativa avisa, e gerar paga "
                                                  "outra vez.")

    def _fatiar(self, orc: dict, ped: dict, alinhamento: dict) -> list[tuple[list[dict], bytes, float, list[dict]]]:
        mp3 = self._arquivos_do_bruto(orc, ped)[0]
        cenas = self._cenas_do(orc, ped)
        todas = palavras(alinhamento)
        feitas = []
        with tempfile.TemporaryDirectory(prefix="narracao-") as tmp:
            if ped["tipo"] == "tomada":
                partes = dividir(todas, [Cena(id=c["id"], texto=c["texto"]) for c in cenas], _duracao(mp3))
                for c, (a, b, _) in zip(cenas, partes, strict=True):
                    self._conferir_trecho(c, b - a)
                for i, (c, (a, b, tempos)) in enumerate(zip(cenas, partes, strict=True)):
                    alvo = Path(tmp) / f"{i}.mp3"
                    cortar_mp3(mp3, alvo, a, b)
                    feitas.append(([c], alvo.read_bytes(), _duracao(alvo), tempos))
            else:
                c = cenas[0]
                [(a, b, tempos)] = dividir(todas, [Cena(id=c["id"], texto=c["texto"])], _duracao(mp3))
                self._conferir_trecho(c, b - a)
                entra = 0.0 if c["id"] == orc["cenas"][0]["id"] else PAUSA_S
                sai = PAUSA_FINAL_S if c["id"] == orc["cenas"][-1]["id"] else PAUSA_S
                alvo = Path(tmp) / "0.mp3"
                por_pausas(mp3, alvo, entra, sai)
                tempos = [{**p, "inicio": round(p["inicio"] + entra, 3), "fim": round(p["fim"] + entra, 3)}
                          for p in tempos]
                feitas.append((cenas, alvo.read_bytes(), _duracao(alvo), tempos))
        return feitas

    def _concluir(self, orc: dict) -> None:
        for c in orc["cenas"]:
            ind, dono, versao = self._indice(c["chave"]), f"{self._dono_de(orc)}/{c['id']}", orc["escolhas"][c["id"]]
            if ind["projetos"].get(dono) != versao:
                ind["projetos"][dono] = versao
                _gravar_json(self._vozes / c["chave"] / "indice.json", ind)
        pagos = [p for p in orc["pedidos"] if p["gasto"] is not None]
        orc["resultado"] = {"gasto": sum(p["gasto"] for p in pagos),
                            "gasto_estimado": any(p["gasto_estimado"] for p in pagos)}
        orc["estado"] = "pronto"
        self._salvar(orc)

    # --- subida ------------------------------------------------------------------------------------------------

    def _retomar(self) -> None:
        """Na subida, acerta a conta do que uma queda deixou no meio, sem rede e sem gerar nada: o gasto aparece
        mesmo que ninguém repita o orçamento."""
        for sobra in self._raiz.rglob(".*.tmp"):
            try:
                if time.time() - sobra.stat().st_mtime > SOBRA_VELHA_S:  # relógio do disco, não o `agora` injetado
                    sobra.unlink(missing_ok=True)
            except OSError:
                continue
        # Um arquivo sem leitura agora não desliga a narração: fica como está, e `_somar` o conta como incerto.
        try:
            orcs = self._ler_orcamentos(pular_sem_leitura=True)
        except _Passageiro:
            orcs = []
        for orc in orcs:
            try:
                if orc["estado"] in ("aberto", "pronto"):
                    continue
                for ped in orc["pedidos"]:
                    if ped["estado"] in ("enviado", "incerto") and not self._adotar_bruto(orc, ped):
                        self._marcar_incerto(orc, ped)
                if orc["estado"] == "gerando":
                    incerto = any(p["estado"] == "incerto" for p in orc["pedidos"])
                    orc["estado"] = "incerto" if incerto else "falhou"
                    self._salvar(orc)
            except (ErroDeJob, OSError, ValueError, KeyError, TypeError) as e:
                log.error("narração: não deu para retomar %s (%s)", orc["id"], type(e).__name__)

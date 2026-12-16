"""Cliente falso do Voicebox: mesma interface de `ClienteVoiceboxBase`, tudo em memória."""
from __future__ import annotations

import math
import struct
import wave
from pathlib import Path
from typing import Any

from motor.voicebox import ErroVoicebox, ModeloBaixando


def escrever_wav(destino: Path, segundos: float = 0.3, taxa: int = 16000) -> None:
    with wave.open(str(destino), "wb") as w:
        w.setnchannels(1)
        w.setsampwidth(2)
        w.setframerate(taxa)
        quadros = b"".join(struct.pack("<h", int(8000 * math.sin(2 * math.pi * 440 * i / taxa)))
                           for i in range(int(segundos * taxa)))
        w.writeframes(quadros)


class ClienteFalso:
    def __init__(self) -> None:
        self.perfis: dict[str, dict[str, Any]] = {
            "p-david": {"id": "p-david", "name": "David", "language": "pt", "voice_type": "cloned",
                        "default_engine": "chatterbox", "sample_count": 1, "description": None},
        }
        self.amostras: list[tuple[str, str, str]] = []
        self.geracoes: dict[str, dict[str, Any]] = {}
        self.pedidos: list[dict[str, Any]] = []
        self.chamadas: list[str] = []
        self.canceladas: list[str] = []
        self.descarregados: list[str] = []
        self.modelos_estado = [{"model_name": "qwen-tts-1.7B", "loaded": False},
                               {"model_name": "chatterbox-tts", "loaded": False}]
        self.tarefas: dict[str, Any] = {"downloads": [], "generations": []}
        # comportamento configurável
        self.consultas_ate_concluir = 2
        self.estado_final = "completed"
        self.erro: Exception | None = None  # levantado em qualquer chamada
        self.erro_amostra: Exception | None = None
        self.baixando_whisper = 0  # quantas vezes /transcribe responde 202
        self.erros_transcrever: list[Exception] = []  # levantados um a um antes de transcrever
        self.sequencia_tarefas: list[dict[str, Any]] = []  # respostas de /tasks/active, uma por consulta
        self.texto_transcrito = "Olá, esta é a minha voz."
        self.vram_usada_mb: Any = None  # vram_used_mb do /health (o Voicebox manda None sem CUDA)

    def _registrar(self, nome: str) -> None:
        self.chamadas.append(nome)
        if self.erro is not None:
            raise self.erro

    def saude(self, timeout_s: float | None = None) -> dict[str, Any]:
        self._registrar("saude")
        return {"status": "healthy", "model_loaded": False, "gpu_available": True,
                "vram_used_mb": self.vram_usada_mb}

    def listar_perfis(self) -> list[dict[str, Any]]:
        self._registrar("listar_perfis")
        return list(self.perfis.values())

    def criar_perfil(self, dados: dict[str, Any]) -> dict[str, Any]:
        self._registrar("criar_perfil")
        perfil = {"id": f"p-{len(self.perfis) + 1}", "voice_type": "cloned", "sample_count": 0,
                  "default_engine": dados.get("default_engine"), "description": dados.get("description"),
                  "name": dados["name"], "language": dados["language"]}
        self.perfis[perfil["id"]] = perfil
        return perfil

    def apagar_perfil(self, perfil_id: str) -> None:
        self._registrar("apagar_perfil")
        self.perfis.pop(perfil_id, None)

    def adicionar_amostra(self, perfil_id: str, audio: Path, transcricao: str) -> dict[str, Any]:
        self._registrar("adicionar_amostra")
        if self.erro_amostra is not None:
            raise self.erro_amostra
        if perfil_id not in self.perfis:
            raise ErroVoicebox(400, f"Profile {perfil_id} not found")
        self.amostras.append((perfil_id, audio.name, transcricao))
        self.perfis[perfil_id]["sample_count"] += 1
        return {"id": f"s-{len(self.amostras)}", "profile_id": perfil_id, "audio_path": "x.wav",
                "reference_text": transcricao}

    def transcrever(self, audio: Path, idioma: str | None, modelo: str | None = None) -> str:
        self._registrar("transcrever")
        self.whisper_usado = modelo
        if self.baixando_whisper > 0:
            self.baixando_whisper -= 1
            raise ModeloBaixando("Whisper model base is being downloaded", "whisper-base")
        if self.erros_transcrever:
            raise self.erros_transcrever.pop(0)
        return self.texto_transcrito

    def gerar(self, pedido: dict[str, Any]) -> dict[str, Any]:
        self._registrar("gerar")
        if pedido["profile_id"] not in self.perfis:
            raise ErroVoicebox(404, "Profile not found")
        self.pedidos.append(pedido)
        gid = f"g-{len(self.geracoes) + 1}"
        perfil = self.perfis[pedido["profile_id"]]
        self.geracoes[gid] = {"id": gid, "status": "generating", "consultas": 0,
                              "engine": pedido.get("engine") or perfil.get("default_engine") or "qwen",
                              "model_size": pedido.get("model_size"), "duration": 0.3, "seed": pedido.get("seed"),
                              "error": None}
        return {"id": gid, "status": "generating"}

    def geracao(self, geracao_id: str) -> dict[str, Any]:
        self._registrar("geracao")
        g = self.geracoes[geracao_id]
        g["consultas"] += 1
        if g["status"] == "generating" and g["consultas"] >= self.consultas_ate_concluir:
            g["status"] = self.estado_final
            if self.estado_final == "failed":
                g["error"] = "CUDA out of memory"
        return dict(g)

    def cancelar(self, geracao_id: str) -> None:
        self._registrar("cancelar")
        self.canceladas.append(geracao_id)

    def baixar_audio(self, geracao_id: str, destino: Path) -> None:
        self._registrar("baixar_audio")
        escrever_wav(destino)

    def tarefas_ativas(self) -> dict[str, Any]:
        self._registrar("tarefas_ativas")
        if self.sequencia_tarefas:
            return self.sequencia_tarefas.pop(0)
        return self.tarefas

    def modelos(self) -> list[dict[str, Any]]:
        self._registrar("modelos")
        return self.modelos_estado

    def descarregar_modelo(self, nome: str) -> None:
        self._registrar("descarregar_modelo")
        self.descarregados.append(nome)
        for m in self.modelos_estado:
            if m["model_name"] == nome:
                m["loaded"] = False


class DesenhistaFalso:
    """Desenhista (OmniVoice) em memória: grava um WAV curto por pedido e guarda as vozes salvas."""

    def __init__(self) -> None:
        self.pedidos: list[dict[str, Any]] = []
        self.vozes: list[dict[str, Any]] = [{"nome": "Cubo Doce 1", "idioma": "pt", "descricao": "doce",
                                               "cliente": "compartilhadas", "voz_id": "compartilhadas/cubo-doce-1",
                                               "origem": "desenhada", "ativa": "v1", "versoes": 1},
                                              {"nome": "Voz Orna", "idioma": "pt", "descricao": "da loja",
                                               "cliente": "ornamentare", "voz_id": "ornamentare/voz-orna",
                                               "origem": "clonada", "ativa": "v1", "versoes": 1}]
        self.historico: dict[str, list[dict[str, Any]]] = {}  # voz_id -> versões (criado na primeira consulta)
        self.gestoes: list[tuple[Any, ...]] = []
        self.criadas: list[dict[str, Any]] = []
        self.falas: list[dict[str, Any]] = []
        self.amostras_pedidas: list[dict[str, Any]] = []
        self.descarregamentos = 0
        self.vram_mb = 0
        self.erro: Exception | None = None

    def desenhar(self, descricao: str, texto: str, idioma: str, semente: int, destino: Path) -> None:
        if self.erro is not None:
            raise self.erro
        self.pedidos.append({"descricao": descricao, "texto": texto, "idioma": idioma, "semente": semente})
        escrever_wav(destino)

    def listar_vozes(self) -> list[dict[str, Any]]:
        if self.erro is not None:
            raise self.erro
        return list(self.vozes)

    def criar_voz(self, nome: str, referencia: Path, texto_referencia: str, descricao: str,
                  idioma: str, cliente: str = "compartilhadas", *, versao_de: str | None = None,
                  ativar: bool = True, metadados: dict[str, Any] | None = None) -> dict[str, Any]:
        if self.erro is not None:
            raise self.erro
        assert referencia.is_file()
        self.criadas.append({"nome": nome, "cliente": cliente, "descricao": descricao, "referencia": referencia.name,
                             "texto_referencia": texto_referencia, "versao_de": versao_de, "ativar": ativar,
                             "metadados": metadados})
        if versao_de is not None:
            meta = self.adicionar_versao(versao_de, ativar=ativar, **(metadados or {}))
            return {**self._voz(versao_de), "versao": meta["versao"]}
        voz = {"nome": nome, "idioma": idioma, "descricao": descricao, "cliente": cliente,
               "voz_id": f"{cliente}/{'-'.join(nome.lower().split())}", "ativa": "v1", "versoes": 1,
               "origem": (metadados or {}).get("origem")}
        self.vozes.append(voz)
        return {**voz, "versao": "v1"}

    # ---- versões ----

    def _voz(self, voz_id: str) -> dict[str, Any]:
        return next(v for v in self.vozes if v["voz_id"] == voz_id)

    def _historico(self, voz: dict[str, Any]) -> list[dict[str, Any]]:
        return self.historico.setdefault(voz["voz_id"], [{"versao": "v1", "origem": voz.get("origem"),
                                                          "velocidade": voz.get("velocidade")}])

    def adicionar_versao(self, voz_id: str, ativar: bool = True, **meta: Any) -> dict[str, Any]:
        voz = self._voz(voz_id)
        historico = self._historico(voz)
        nova = {**meta, "versao": f"v{len(historico) + 1}"}
        historico.append(nova)
        voz["versoes"] = len(historico)
        if ativar:
            voz["ativa"] = nova["versao"]
        return nova

    def _info(self, voz: dict[str, Any]) -> dict[str, Any]:
        ativa = voz.get("ativa", "v1")
        return {"nome": voz["nome"], "cliente": voz["cliente"], "voz_id": voz["voz_id"], "ativa": ativa,
                "versoes": [{**v, "ativa": v["versao"] == ativa} for v in self._historico(voz)]}

    def versoes(self, voz_id: str, cliente: str | None = None) -> dict[str, Any]:
        return self._info(self._voz(voz_id))

    def ativar_versao(self, voz_id: str, versao: str, cliente: str | None = None) -> dict[str, Any]:
        self.gestoes.append(("ativar", voz_id, versao, cliente))
        voz = self._voz(voz_id)
        voz["ativa"] = versao
        return self._info(voz)

    def apagar_versao(self, voz_id: str, versao: str, cliente: str | None = None) -> dict[str, Any]:
        self.gestoes.append(("apagar_versao", voz_id, versao, cliente))
        voz = self._voz(voz_id)
        self.historico[voz_id] = [v for v in self._historico(voz) if v["versao"] != versao]
        voz["versoes"] = len(self.historico[voz_id])
        return self._info(voz)

    def renomear_voz(self, voz_id: str, novo_nome: str, cliente: str | None = None) -> dict[str, Any]:
        self.gestoes.append(("renomear", voz_id, novo_nome, cliente))
        voz = self._voz(voz_id)
        historico = self._historico(voz)
        voz["nome"] = novo_nome
        voz["voz_id"] = f"{voz['cliente']}/{'-'.join(novo_nome.lower().split())}"
        self.historico[voz["voz_id"]] = historico
        return self._info(voz)

    def falar(self, voz: str, texto: str, idioma: str, semente: int, velocidade: float | None,
              destino: Path, voz_id: str | None = None, cliente: str | None = None,
              versao: str | None = None, timeout_s: float | None = None) -> None:
        if self.erro is not None:
            raise self.erro
        self.falas.append({"voz": voz, "texto": texto, "idioma": idioma, "semente": semente,
                           "velocidade": velocidade, "voz_id": voz_id, "cliente": cliente, "versao": versao,
                           **({"timeout_s": timeout_s} if timeout_s is not None else {})})
        escrever_wav(destino)

    def gerar_amostra(self, voz_id: str, versao: str | None = None, refazer: bool = False) -> dict[str, Any]:
        if self.erro is not None:
            raise self.erro
        self.amostras_pedidas.append({"voz_id": voz_id, "versao": versao, "refazer": refazer})
        versao = versao or self._voz(voz_id).get("ativa") or "v1"
        return {"voz_id": voz_id, "versao": versao, "arquivo": f"amostras/{voz_id}/{versao}.wav", "gerada": True}

    def descarregar(self) -> None:
        self.descarregamentos += 1

    def saude(self, timeout_s: float | None = None) -> dict[str, Any]:
        if self.erro is not None:
            raise self.erro
        return {"status": "ok", "carregado": self.vram_mb > 0, "vram_mb": self.vram_mb}

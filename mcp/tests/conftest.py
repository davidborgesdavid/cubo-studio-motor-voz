import hashlib
import json
import re

import httpx
import pytest
from starlette.testclient import TestClient

from studio_mcp.config import Settings
from studio_mcp.servidor import criar_app

# as MESMAS regras da central real (studio_api/app.py, ler_arquivo) para o token do MCP no GET /arquivos: a saída
# dos jobs que ele criou e a mídia das versões (MIDIA_MCP); o resto é 403 — os testes pegam link que não abriria.
# A central não é dependência do MCP: com ela instalada, a regra vem dela; sem, esta cópia, que
# test_regra_midia.py compara com o código da central (falha se as duas divergirem).
try:
    from studio_api.app import AMOSTRA_MCP, MIDIA_MCP
except ImportError:
    _SEG = r"[^/\\\x00]"
    MIDIA_MCP = re.compile(
        rf"clientes/[a-z0-9][a-z0-9_-]{{0,99}}/projetos/{_SEG}{{1,200}}/"
        rf"(?:entregas/{_SEG}{{1,200}}\.(?i:mp4|jpg)"
        rf"|\.tmp/previa-{_SEG}{{0,200}}\.(?i:mp4|jpg)"
        rf"|\.tmp/{_SEG}{{0,200}}folha{_SEG}{{0,200}}\.(?i:jpg))")
    AMOSTRA_MCP = re.compile(r"vozes-omni/amostras/[a-z0-9][a-z0-9_-]{0,49}/[a-z0-9]+(?:-[a-z0-9]+)*/v[0-9]{1,4}\.wav")
SAIDA_DE_JOB = re.compile(r"trabalho/(j_\d{8}_\d{6}_[0-9a-f]{4})/saida/.+")


def mcp_pode_ler(rel: str, jobs: dict) -> bool:
    if any(p in (".", "..") for p in rel.split("/")) or "\\" in rel:
        return False
    m = SAIDA_DE_JOB.fullmatch(rel)
    return ((m is not None and m.group(1) in jobs) or MIDIA_MCP.fullmatch(rel) is not None
            or AMOSTRA_MCP.fullmatch(rel) is not None)


TOKEN_HERMES = "h" * 40
TOKEN_SEM_VOZ = "s" * 40
TOKEN_JOAO = "j" * 40
TOKEN_SEM_DONO = "d" * 40
HOST = "studio-mcp.cubosuite.com.br"


def sha(t: str) -> str:
    return hashlib.sha256(t.encode()).hexdigest()


class CentralFalsa:
    """Imita a studio-api: jobs de voz concluem na 1ª consulta (ou ficam rodando, se `lento`)."""

    def __init__(self):
        self.jobs: dict[str, dict] = {}
        self.arquivos: dict[str, bytes] = {}
        self.lento = False
        self.na_fila = False
        self.etapa = ""
        self.erro_criar: tuple[int, dict] | None = None
        self.recebidos: list[tuple[str, str]] = []
        # quadro de revisão: versões por marca e os pedidos de mover recebidos
        self.revisao: dict[str, list[dict]] = {
            "acme": [{"projeto": "reel-1", "versao": "v1.mp4", "tipo": "entrega", "status": "reprovado",
                      "rotulo": "Reprovado", "ultimo_motivo_reprovacao": "logo cortado", "historico": []},
                     {"projeto": "reel-1", "versao": "v2.mp4", "tipo": "entrega", "status": "produzido",
                      "rotulo": "Produzido", "ultimo_motivo_reprovacao": None, "historico": []}],
            "ldelinda": [{"projeto": "x", "versao": "v1.mp4", "tipo": "entrega", "status": "produzido",
                          "rotulo": "Produzido", "ultimo_motivo_reprovacao": None, "historico": []}]}
        self.movidos: list[dict] = []
        self.caps_extra: dict[str, dict] = {}  # capacidades a mais no /capacidades
        self.produzir: dict = {"estado": "previa", "previa": ".tmp/previa-1.mp4", "duracao_s": 31.5, "receita": "pergunta",
                               "motor": "seca", "voz": None, "decisoes": {"gancho": "junto"},
                               "feitas": [{"etapa": "build"}, {"etapa": "previa"}]}
        self.resultado_extra: dict = {}  # campos a mais no resultado.json dos comandos soltos (ex.: qc, aviso da prévia)
        self.corpos: list[dict] = []  # corpos do POST /jobs, como chegaram
        self.erro_job: dict | None = None  # job que termina em erro, com este {codigo, mensagem}
        self.envios: dict[str, dict] = {}
        self.partes: dict[tuple[str, int], bytes] = {}
        self.folha: bytes | None = None  # jpg da folha de quadros nas saídas de produzir/previa
        self.lista_jobs: list[dict] = []  # GET /jobs
        self.horas_pedidas: list[str | None] = []  # o ?horas= de cada GET /jobs
        self.erro_capacidades = False  # /capacidades responde 502
        self.leves: dict[str, dict] = {"videos-clientes": {"clientes": [
            {"cliente": "acme", "nome": "Acme Ltda", "receitas": ["pergunta", "narrado"], "receita_padrao": "pergunta",
             "projetos": 2},
            {"cliente": "ldelinda", "nome": "L de Linda", "receitas": ["pergunta"], "receita_padrao": "pergunta",
             "projetos": 1}]}}  # resultado.json dos comandos leves (videos-clientes, videos-projetos, pronuncia)
        self.ocupado: dict[str, int] = {}  # capacidade -> quantas vezes ainda responder 409 OCUPADO
        self.range_nativo = False  # /arquivos responde 206 sozinha
        self.vozes: list[dict] = [{"nome": "David"}]  # vozes.json do listar-vozes
        self.tags_vozes: dict | None = None  # "tags" do vozes.json (o catálogo das tags do motor)
        self.fala_extra: dict = {}  # campos a mais no fala.json (ex.: texto_falado)
        self.status_extra: dict = {}  # campos a mais no GET /jobs/{id} (ex.: status na_fila, previsao_inicio)
        self.estado_pedidos: list[str | None] = []  # o ?cliente= de cada GET /estado
        # cadastro (10/12): /marca/*, envios que já nascem concluídos e imagens (prancha, catálogo) nas saídas
        self.site_marca: dict = {"site": "https://x.com.br/", "cores": {"primaria": "#C8102E", "fundo": "#FFFFFF",
                                 "texto": "#1A1A1A"}, "paleta": ["#C8102E"], "fontes": ["Lexend"], "google_fonts": ["Lexend"]}
        self.fontes_recusadas: set[str] = set()  # famílias que voltam FONTE_NAO_LIVRE
        self.pedidos_marca: list[tuple[str, dict]] = []  # (caminho, corpo) dos POST /marca/*
        self.envios_concluem = False  # True: envio trazer já nasce concluido com nome_final = nome
        self.imagens: dict[str, bytes] = {}  # capacidade → jpg devolvido como "folha" (prancha, catálogo)
        self.historico_itens: list[dict] = []  # GET /historico
        self.historico_params: list[dict] = []  # o query string de cada GET /historico
        self.marcados: list[tuple[str, dict]] = []  # (job_id, corpo) de cada POST /historico/{id}
        self.status_final: dict = {}  # campos a mais no GET /jobs/{id} de job terminado (historico, cota)
        self.falas_corpos: list[dict] = []        # corpos do POST /voz/falas
        self.vozes_com_erro: set[str] = set()     # vozes que voltam com erro na linha
        self.erro_falas: tuple[int, dict] | None = None  # resposta inteira de erro (ex.: 429 da cota)
        self.vozes_sem_audio: set[str] = set()   # falar destas vozes conclui sem o áudio nas saídas

    def __call__(self, req: httpx.Request) -> httpx.Response:
        caminho = req.url.path
        self.recebidos.append((req.method, caminho))
        if req.headers.get("authorization") != f"Bearer {'v' * 40}":
            return httpx.Response(401, json={"codigo": "NAO_AUTORIZADO", "mensagem": "x"})
        if caminho in ("/marca/site", "/marca/fontes-google") and req.method == "POST":
            corpo = json.loads(req.content)
            self.pedidos_marca.append((caminho, corpo))
            if caminho == "/marca/site":
                return httpx.Response(200, json=self.site_marca)
            if corpo["familia"] in self.fontes_recusadas:
                return httpx.Response(400, json={"codigo": "FONTE_NAO_LIVRE", "mensagem": "não é livre"})
            envios = []
            for peso in (400, 700):
                eid = f"{len(self.envios):032d}"
                nome = f"{corpo['familia'].lower().replace(' ', '-')}-latin-{peso}-normal.woff2"
                self.envios[eid] = {"id": eid, "quem": corpo["quem"], "cliente": corpo["cliente"], "tipo": "marca",
                                    "nome": nome, "estado": "concluido", "nome_final": nome, "destino": None,
                                    "erro": None, "aviso": None}
                envios.append({"id": eid, "arquivo": nome, "estado": "baixando"})
            return httpx.Response(202, json={"familia": corpo["familia"], "licenca": "OFL", "origem": "Google Fonts",
                                             "envios": envios})
        if caminho in ("/envios", "/envios/trazer") and req.method == "POST":
            corpo = json.loads(req.content)
            eid = f"{len(self.envios):032d}"
            tamanho = corpo.get("tamanho") or 0
            self.envios[eid] = {"id": eid, **corpo, "estado": "aberto" if caminho == "/envios" else "baixando",
                                "parte_bytes": 10, "partes": -(-tamanho // 10) if tamanho else None,
                                "expira_em": "2026-12-07T16:00:00+00:00", "nome_final": None, "destino": None,
                                "erro": None, "aviso": None, "recebidas": 0}
            if self.envios_concluem and caminho == "/envios/trazer":
                self.envios[eid] |= {"estado": "concluido", "nome_final": corpo["nome"]}
            return httpx.Response(201 if caminho == "/envios" else 202, json=self.envios[eid])
        m = re.fullmatch(r"/envios/([0-9A-Za-z_-]{32})(?:/partes/(\d+)|/(concluir))?", caminho)
        if m:
            envio = self.envios.get(m.group(1))
            if envio is None:
                return httpx.Response(404, json={"codigo": "NAO_ENCONTRADO", "mensagem": "envio não encontrado"})
            if m.group(2) is not None:
                self.partes[(m.group(1), int(m.group(2)))] = req.content
                return httpx.Response(200, json={"envio_id": m.group(1), "parte": int(m.group(2)),
                                                 "bytes": len(req.content)})
            if m.group(3):
                envio["estado"] = "juntando"
                return httpx.Response(202, json=envio)
            if req.url.params.get("quem") != envio["quem"]:
                return httpx.Response(404, json={"codigo": "NAO_ENCONTRADO", "mensagem": "envio não encontrado"})
            return httpx.Response(200, json=envio)
        if caminho == "/capacidades" and self.erro_capacidades:
            return httpx.Response(502, json={"codigo": "MOTOR_INDISPONIVEL", "mensagem": "registro fora do ar"})
        if caminho == "/capacidades":
            props = {"cliente": {"type": "string"}, "projeto": {"type": "string"}, "de": {"type": "string"}}
            return httpx.Response(200, json={"capacidades": {
                "videos-previa": {"padrao": "motor-videos", "motores": {"motor-videos": {
                    "pesada": True, "vram_mb": 0, "parametros": {"type": "object", "properties": props}}}},
                "videos-receitas": {"padrao": "motor-videos", "motores": {"motor-videos": {
                    "pesada": False, "vram_mb": 0,
                    "parametros": {"type": "object", "properties": {"cliente": {"type": "string"}}}}}},
                **self.caps_extra},
                "motores_com_erro": []})
        if caminho == "/estado":
            # como a central responde ao token mcp: id e cliente só dos jobs do ?cliente= pedido; vagas sem ids
            pedido = req.url.params.get("cliente")
            self.estado_pedidos.append(pedido)
            fila = [{**({"id": j["id"], "cliente": j["cliente"]} if pedido and j["cliente"] == pedido else {}),
                     "capacidade": j["capacidade"], "posicao": i + 1,
                     "etapa": "aguardando o job j_20261203_000000_ffff (falar) terminar"}
                    for i, j in enumerate(self.jobs.values()) if self.na_fila]
            return httpx.Response(200, json={"trava": {"ocupada": bool(fila),
                                                       "por_motor": {"motor-voz": True} if fila else {}},
                                             "fila": fila})
        if caminho == "/revisao":
            cliente = req.url.params.get("cliente")
            if cliente not in self.revisao:
                return httpx.Response(404, json={"codigo": "NAO_ENCONTRADO", "mensagem": "cliente não encontrado"})
            return httpx.Response(200, json={"cliente": cliente, "versoes": self.revisao[cliente]})
        if caminho == "/revisao/mover":
            corpo = json.loads(req.content)
            self.movidos.append(corpo)
            achada = next((v for v in self.revisao.get(corpo["cliente"], [])
                           if v["projeto"] == corpo["projeto"] and v["versao"] == corpo["versao"]), None)
            if achada is None:
                return httpx.Response(404, json={"codigo": "NAO_ENCONTRADO", "mensagem": "versão não encontrada"})
            if corpo["para"] == "aprovado" and achada["status"] == "produzido":
                return httpx.Response(409, json={"codigo": "TRANSICAO_INVALIDA",
                                                 "mensagem": "de Produzido a versão não pode ir para Aprovado"})
            achada["status"] = corpo["para"]
            return httpx.Response(200, json={"cliente": corpo["cliente"], **achada})
        if req.method == "DELETE" and caminho.startswith("/jobs/"):
            job = self.jobs[caminho.rsplit("/", 1)[1]]
            job["cancelado"] = True
            return httpx.Response(200, json={**job, "status": "erro"})
        if req.method == "GET" and caminho == "/jobs":
            self.horas_pedidas.append(req.url.params.get("horas"))
            return httpx.Response(200, json={"jobs": self.lista_jobs})
        if req.method == "POST" and caminho == "/voz/falas":
            corpo = json.loads(req.content)
            self.falas_corpos.append(corpo)
            if self.erro_falas:
                return httpx.Response(self.erro_falas[0], json=self.erro_falas[1])
            falas = []
            for voz in corpo["vozes"]:
                if voz in self.vozes_com_erro:
                    falas.append({"voz": voz, "erro": {"codigo": "VOZ_NAO_ENCONTRADA", "mensagem": f"voz {voz} não existe"}})
                    continue
                parametros = {"voz": voz, "texto": corpo["texto"], "idioma": corpo.get("idioma", "pt"),
                              "formato": corpo.get("formato", "wav")}
                for chave_corpo, chave in (("dono_vozes", "cliente"), ("pronuncia_cliente", "pronuncia_cliente"),
                                           ("velocidade", "velocidade"), ("semente", "semente")):
                    if corpo.get(chave_corpo) is not None:
                        parametros[chave] = corpo[chave_corpo]
                interno = httpx.Request("POST", "http://central/jobs", headers={"authorization": req.headers["authorization"]},
                                        json={"capacidade": "falar", "parametros": parametros, "entradas": [],
                                              "cliente": corpo["cliente"]})
                jid = self(interno).json()["id"]
                falas.append({"voz": voz, "job_id": jid, "status": "na_fila", "expira_em": "2027-01-11T13:00:00+00:00"})
            return httpx.Response(202, json={"falas": falas, "semente": corpo.get("semente"),
                                             "comparacao": "abc123def456",
                                             "cota": {"cliente": corpo["pronuncia_cliente"], "usado": len(falas),
                                                      "limite": 50, "aviso": False}
                                             if corpo.get("pronuncia_cliente") else None})
        if req.method == "POST" and caminho == "/jobs":
            if self.erro_criar:
                return httpx.Response(self.erro_criar[0], json=self.erro_criar[1])
            corpo = json.loads(req.content)
            if self.ocupado.get(corpo["capacidade"]):
                self.ocupado[corpo["capacidade"]] -= 1
                return httpx.Response(409, json={"codigo": "OCUPADO", "mensagem": "motor ocupado",
                                                 "detalhes": {"tentar_em_s": 0}})
            self.corpos.append(corpo)
            jid = f"j_20261203_120000_{len(self.jobs):04x}"
            previa = "previa-REPROVADA.mp4" if self.produzir.get("estado") == "reprovado" else "previa.mp4"
            saida = f"trabalho/{jid}/saida"
            saidas = {"falar": [f"{saida}/fala.mp3", f"{saida}/fala.json"],
                      "listar-vozes": [f"{saida}/vozes.json"],
                      "clonar-voz": [f"{saida}/voz.json"],
                      "videos-produzir": [f"{saida}/resultado.json", f"{saida}/arquivos/{previa}"],
                      "desenhar-voz": [f"{saida}/previa-s0.mp3", f"{saida}/desenho.json"]}.get(corpo["capacidade"],
                                                                [f"{saida}/resultado.json",
                                                                 f"{saida}/arquivos/entregas/output-v1.mp4"])
            self.arquivos[f"{saida}/resultado.json"] = json.dumps(
                {"cliente": corpo["parametros"].get("cliente"), "projeto": corpo["parametros"].get("projeto"),
                 **({"produzir": self.produzir} if corpo["capacidade"] == "videos-produzir" else self.resultado_extra)}).encode()
            self.arquivos[f"{saida}/fala.mp3"] = b"ID3-audio"
            self.arquivos[f"{saida}/fala.json"] = json.dumps({"voz": {"nome": "David"}, **self.fala_extra}).encode()
            self.arquivos[f"{saida}/vozes.json"] = json.dumps(
                {"vozes": self.vozes, **({"tags": self.tags_vozes} if self.tags_vozes else {})}).encode()
            self.arquivos[f"{saida}/previa-s0.mp3"] = b"ID3-previa"
            self.arquivos[f"{saida}/desenho.json"] = json.dumps(
                {"descricao": corpo["parametros"].get("descricao"), "voz": None,
                 "previas": [{"semente": 0, "arquivo": "previa-s0.mp3"}]}).encode()
            self.arquivos[f"{saida}/voz.json"] = json.dumps({"nome": corpo["parametros"].get("nome")}).encode()
            if corpo["capacidade"] == "falar" and corpo["parametros"].get("voz") in self.vozes_sem_audio:
                saidas = [f"{saida}/fala.json"]
            if self.folha is not None and corpo["capacidade"] in ("videos-produzir", "videos-previa"):
                saidas = [*saidas, f"{saida}/arquivos/folha-1.jpg"]
                self.arquivos[f"{saida}/arquivos/folha-1.jpg"] = self.folha
            if corpo["capacidade"] in self.leves:
                saidas = [f"{saida}/resultado.json"]
                self.arquivos[f"{saida}/resultado.json"] = json.dumps(self.leves[corpo["capacidade"]]).encode()
            if corpo["capacidade"] in self.imagens:
                saidas = [*saidas, f"{saida}/arquivos/prancha-1.jpg"]
                self.arquivos[f"{saida}/arquivos/prancha-1.jpg"] = self.imagens[corpo["capacidade"]]
            self.jobs[jid] = {"id": jid, "capacidade": corpo["capacidade"], "saidas": saidas,
                              "parametros": corpo["parametros"], "entradas": corpo["entradas"],
                              "cliente": corpo.get("cliente"),
                              "estimativa_s": corpo.get("estimativa_s", 0)}
            return httpx.Response(202, json={"id": jid, "status": "aceito"})
        if req.method == "GET" and caminho == "/historico":
            self.historico_params.append(dict(req.url.params))
            return httpx.Response(200, json={"itens": self.historico_itens})
        if req.method == "POST" and caminho.startswith("/historico/"):
            jid, corpo = caminho.rsplit("/", 1)[1], json.loads(req.content)
            self.marcados.append((jid, corpo))
            guardado = bool(corpo.get("guardado"))
            return httpx.Response(200, json={"id": jid, "guardado": guardado,
                                             "expira_em": None if guardado else "2027-01-11T15:00:00+00:00"})
        if caminho.startswith("/jobs/"):
            job = self.jobs[caminho.rsplit("/", 1)[1]]
            status = "rodando" if self.lento else "erro" if self.erro_job else "concluido"
            return httpx.Response(200, json={**job, "status": status, "progresso": 0.5, "erro": self.erro_job,
                                             "etapa": self.etapa, **(self.status_extra if self.lento else self.status_final)})
        if caminho.startswith("/arquivos/"):
            rel = caminho[len("/arquivos/"):]
            if req.method == "PUT":
                self.arquivos[rel] = req.content
                return httpx.Response(200, json={"caminho": rel})
            if not mcp_pode_ler(rel, self.jobs):
                return httpx.Response(403, json={"codigo": "PROIBIDO", "mensagem": "fora do escopo do mcp"})
            if rel in self.arquivos:
                dados, faixa = self.arquivos[rel], req.headers.get("range")
                if self.range_nativo and faixa:
                    ini, fim = (int(x) for x in faixa.removeprefix("bytes=").split("-"))
                    return httpx.Response(206, content=dados[ini:fim + 1], headers={
                        "content-range": f"bytes {ini}-{fim}/{len(dados)}", "content-type": "video/mp4"})
                return httpx.Response(200, content=dados)
            return httpx.Response(404, json={"codigo": "NAO_ENCONTRADO", "mensagem": rel})
        return httpx.Response(404)


@pytest.fixture
def central():
    return CentralFalsa()


@pytest.fixture
def cfg():
    return Settings(central_token="v" * 40, segredo_links="k" * 40, espera_max_s=1, jobs_por_hora=5,
                    clientes={"hermes-david": {"token_sha256": sha(TOKEN_HERMES), "escopos": ["voz", "voz-clonar", "videos"],
                                               "clientes": ["acme"], "cliente_voz": "cubo"},
                              "hermes-sem-dono": {"token_sha256": sha(TOKEN_SEM_DONO), "escopos": ["voz", "voz-clonar"]},
                              "hermes-joao": {"token_sha256": sha(TOKEN_JOAO), "escopos": ["voz"]},
                              "outro": {"token_sha256": sha(TOKEN_SEM_VOZ), "escopos": ["imagem"]}})


class SessaoMcp:
    """Cliente JSON-RPC mínimo do Streamable HTTP (o que o Hermes faz por baixo)."""

    def __init__(self, http: TestClient, token: str | None):
        self.http = http
        self.base = {"Accept": "application/json, text/event-stream", "Host": HOST}
        if token:
            self.base["Authorization"] = f"Bearer {token}"
        self.sessao = None
        self.n = 0

    def pedir(self, metodo: str, params: dict | None = None) -> httpx.Response:
        self.n += 1
        cab = dict(self.base)
        if self.sessao:
            cab["mcp-session-id"] = self.sessao
        return self.http.post("/mcp", headers=cab, json={"jsonrpc": "2.0", "id": self.n, "method": metodo,
                                                         "params": params or {}})

    @staticmethod
    def corpo(r: httpx.Response) -> dict:
        if r.headers.get("content-type", "").startswith("text/event-stream"):
            dados = [ln[5:].strip() for ln in r.text.splitlines() if ln.startswith("data:")]
            return json.loads(dados[-1])
        return r.json()

    def iniciar(self) -> dict:
        r = self.pedir("initialize", {"protocolVersion": "2025-06-18", "capabilities": {},
                                      "clientInfo": {"name": "teste", "version": "0"}})
        assert r.status_code == 200, r.text
        self.sessao = r.headers.get("mcp-session-id")
        cab = {**self.base, **({"mcp-session-id": self.sessao} if self.sessao else {})}
        self.http.post("/mcp", headers=cab, json={"jsonrpc": "2.0", "method": "notifications/initialized"})
        return self.corpo(r)

    def chamar(self, ferramenta: str, args: dict | None = None) -> dict:
        r = self.pedir("tools/call", {"name": ferramenta, "arguments": args or {}})
        assert r.status_code == 200, r.text
        return self.corpo(r)["result"]


@pytest.fixture
def montar(cfg, central):
    def _montar(token: str | None = TOKEN_HERMES):
        app = criar_app(cfg, httpx.MockTransport(central), intervalo_s=0.01)
        http = TestClient(app, base_url=f"http://{HOST}")
        http.__enter__()
        return http, SessaoMcp(http, token)

    return _montar

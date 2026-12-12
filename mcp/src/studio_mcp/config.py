"""Configuração do MCP do cubo-studio. Variáveis com prefixo MCP_ (mapas em JSON)."""
from __future__ import annotations

import re

from pydantic import AliasChoices, BaseModel, Field, SecretStr, field_validator, model_validator
from pydantic_settings import BaseSettings, SettingsConfigDict


# nome de cada token: vai para a central como `cliente` dos jobs e `quem` no quadro de revisão (mesmo padrão dela)
NOME_TOKEN = re.compile(r"^[A-Za-z0-9_.-]{1,64}$")


class Cliente(BaseModel):
    """Quem conecta no MCP (um Hermes, o Claude...). O token fica só como sha256."""

    token_sha256: str = Field(pattern=r"^[0-9a-f]{64}$")
    # ex.: ["voz"]; cada módulo de ferramentas exige um escopo. "voz-clonar" libera clonar_voz (cadastra e
    # altera perfis de voz, que são de todos): só para quem é dono das vozes.
    escopos: list[str] = Field(min_length=1)
    # clientes (marcas, pastas clientes/<c>) que este Hermes edita no motor de vídeos; ["*"] = todos
    clientes: list[str] = Field(default_factory=list)
    # dono das vozes no motor de voz (grupo vozes-omni/<cliente_voz>, ex.: "cubo" para a voz David Borges).
    # O MCP manda como `cliente` ao motor em listar/falar/desenhar/clonar; o Hermes nunca escolhe. Ausente = o
    # motor só enxerga as vozes compartilhadas, e clonar_voz é recusado.
    cliente_voz: str | None = Field(default=None, pattern=r"^[a-z0-9][a-z0-9_-]{0,49}$")


class Settings(BaseSettings):
    # variável vazia no Coolify = usar o padrão (MCP_HOSTS= derrubava o container)
    model_config = SettingsConfigDict(env_prefix="MCP_", env_ignore_empty=True)

    # central do estúdio, pela rede interna do compose (nunca pelo túnel)
    central_url: str = "http://api:8000"
    # token restrito da central (STUDIO_TOKEN_MCP: voz + videos-*); o completo nunca entra aqui.
    # MCP_CENTRAL_TOKEN_VOZ é o nome antigo (só voz) e continua aceito.
    central_token: SecretStr = Field(min_length=32,
                                     validation_alias=AliasChoices("MCP_CENTRAL_TOKEN", "MCP_CENTRAL_TOKEN_VOZ",
                                                                   "central_token"))
    # {"hermes-david": {"token_sha256": "...", "escopos": ["voz"]}}
    clientes: dict[str, Cliente] = Field(min_length=1)
    # chave dos links assinados de download
    segredo_links: SecretStr = Field(min_length=32)
    url_publica: str = "https://studio-mcp.cubosuite.com.br"
    # hosts aceitos (proteção contra DNS rebinding do SDK)
    hosts: list[str] = Field(default_factory=lambda: ["studio-mcp.cubosuite.com.br"])
    link_horas: int = 24
    audio_inline_mb: int = 5
    jobs_por_hora: int = 60
    # o túnel da Cloudflare corta resposta parada por 100 s; ferramentas esperam no máximo isto
    espera_max_s: int = 80

    # OAuth com a senha do estúdio (conector personalizado do claude.ai). Sem o sha256 da senha = desligado: as rotas
    # OAuth respondem 404 e o 401 de /mcp não anuncia OAuth. A senha nasce com scripts/criar-senha-mcp.sh (cubo-render).
    oauth_senha_sha256: str | None = Field(default=None, pattern=r"^[0-9a-f]{64}$")
    # quem o claude.ai vira depois da senha: precisa existir em MCP_CLIENTES (herda escopos, clientes e cliente_voz)
    oauth_identidade: str = "claude-web-david"
    # redirect_uri aceitos no cadastro dinâmico (comparação exata)
    oauth_redirects: list[str] = Field(default_factory=lambda: ["https://claude.ai/api/mcp/auth_callback",
                                                                "https://claude.com/api/mcp/auth_callback"])
    # clientes, códigos e tokens (só sha256) em <pasta>/oauth.json; volume próprio do MCP
    oauth_dir: str = "/studio/mcp-oauth"

    @field_validator("clientes")
    @classmethod
    def _nomes_validos(cls, clientes: dict[str, Cliente]) -> dict[str, Cliente]:
        # falha ao carregar, e não com 422 da central a cada revisao_mover/video
        ruins = [n for n in clientes if not NOME_TOKEN.match(n)]
        if ruins:
            raise ValueError(f"nome de token fora do padrão {NOME_TOKEN.pattern}: {ruins}")
        return clientes

    @model_validator(mode="after")
    def _identidade_oauth_existe(self) -> "Settings":
        if self.oauth_senha_sha256 and self.oauth_identidade not in self.clientes:
            raise ValueError(f"MCP_OAUTH_IDENTIDADE {self.oauth_identidade!r} não existe em MCP_CLIENTES")
        return self

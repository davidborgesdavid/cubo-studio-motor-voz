from __future__ import annotations

from pathlib import Path
from typing import Annotated

from pydantic import Field, SecretStr, field_validator
from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    """Configuração da central. Variáveis de ambiente com prefixo STUDIO_ (listas e mapas em JSON)."""

    model_config = SettingsConfigDict(env_prefix="STUDIO_")

    root: Path
    token: SecretStr = Field(min_length=32)
    # token restrito a falar/clonar-voz/listar-vozes, para acesso externo (ex.: Hermes); ausente = desligado
    token_voz: Annotated[SecretStr, Field(min_length=32)] | None = None
    # token do MCP do estúdio: voz + motor de vídeos (videos-*); mesmas regras de arquivo do token de voz
    token_mcp: Annotated[SecretStr, Field(min_length=32)] | None = None
    motores: list[str] = Field(default_factory=list)
    padroes: dict[str, str] = Field(default_factory=dict)
    janela_dias: list[int] = Field(default_factory=lambda: [0, 1, 2, 3, 4])
    janela_inicio: str = "11:15"
    janela_fim: str = "13:00"
    fuso: str = "America/Sao_Paulo"
    vram_margem_mb: int = 1024
    max_leves: int = 2
    max_arquivo_mb: int = 50
    motor_tolerancia_s: int = 60
    # teto de execução de cada job: max(3 × estimativa_s, teto_min_s); passou = TEMPO_ESGOTADO e a vaga é liberada
    # (3 h: o motor de vídeos dá timeout_s de 3 h ao render e ao entregar; a central não corta antes dele)
    teto_min_s: int = Field(default=10800, ge=60)
    # Fila: job pesado nunca recebe 409/423; espera a vez, a janela e a GPU livre (um pesado por motor; jobs de
    # GPU grande (≥1 GB) continuam um de cada vez)
    fila: bool = True
    fila_intervalo_s: float = 5.0  # 0 = sem laço em segundo plano (testes)
    fila_max_h: float = 24.0
    # varredura de trabalho/ (GET /jobs, /estado, fila) reaproveitada por até isto; escrita da central invalida
    jobs_cache_s: float = Field(default=1.5, ge=0, le=5)
    # cota diária de gerações por cliente (marca), quando nem trabalho/cotas.json nem cliente.json "cota_diaria" dizem
    cota_padrao: int = Field(default=100, ge=1, le=100000)
    fila_rodada_min_s: float = 1.0  # GET /jobs de job na fila só move a fila se a última rodada for mais velha
    # painel dos clientes (/painel): SHA-256 (hex) da senha do usuário "david"; vazio = painel desligado
    painel_senha_sha256: Annotated[str, Field(pattern=r"^[0-9a-fA-F]{64}$")] | None = None
    # editor no Studio (peça 3): URL interna do motor-videos e a chave compartilhada com ele (MOTOR_EDITOR_CHAVE);
    # qualquer um vazio (ou o painel desligado) = botão escondido e rotas do editor inexistentes
    editor_motor_url: Annotated[str, Field(pattern=r"^https?://[^\s/?#]+/?$")] | None = None
    editor_chave: Annotated[SecretStr, Field(min_length=32)] | None = None

    @field_validator("token_voz", "token_mcp", "painel_senha_sha256", "editor_motor_url", "editor_chave",
                     mode="before")
    @classmethod
    def _vazio_desliga(cls, valor: object) -> object:
        # o compose passa "" quando a variável não existe no Coolify
        return None if valor in ("", None) else valor

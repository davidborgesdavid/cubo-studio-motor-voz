# desenhista: OmniVoice BR-PT. Imagem própria (o OmniVoice pede transformers 5.x, incompatível com o qwen-tts do
# Voicebox). torch cu128 roda no driver 595 da cubo-render (testado em 04/12/2026).
FROM python:3.12-slim

ENV PIP_NO_CACHE_DIR=1 PYTHONUNBUFFERED=1 \
    # o transformers 5.x baixa kernels do Hub (liger) que compilam com Triton e exigem um compilador C
    USE_HUB_KERNELS=0

# Versões TODAS travadas (requisitos.txt = pip freeze do ambiente testado na cubo-render em 04/12/2026, sem o
# torch e sem o pacote kernels). Solto, o pip puxou opentelemetry-api 1.46, que quebra a telemetria do FastAPI
# 0.165 (todo pedido virava "500 Internal Server Error"). Para atualizar: testar num venv e gerar de novo.
COPY requisitos.txt /tmp/requisitos.txt
RUN pip install torch==2.8.0 torchaudio==2.8.0 --index-url https://download.pytorch.org/whl/cu128 \
 && pip install --no-deps -r /tmp/requisitos.txt

WORKDIR /desenhista
COPY servidor.py vozes.py ./
EXPOSE 8100
CMD ["python", "-m", "uvicorn", "servidor:app", "--host", "0.0.0.0", "--port", "8100"]

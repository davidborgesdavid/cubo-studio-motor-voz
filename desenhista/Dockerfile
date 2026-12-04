# desenhista: OmniVoice BR-PT. Imagem própria (o OmniVoice pede transformers 5.x, incompatível com o qwen-tts do
# Voicebox). torch cu128 roda no driver 595 da cubo-render (testado em 04/12/2026).
FROM python:3.12-slim

ENV PIP_NO_CACHE_DIR=1 PYTHONUNBUFFERED=1 \
    # o transformers 5.x baixa kernels do Hub (liger) que compilam com Triton e exigem um compilador C
    USE_HUB_KERNELS=0

RUN pip install torch==2.8.0 torchaudio==2.8.0 --index-url https://download.pytorch.org/whl/cu128 \
 && pip install omnivoice==0.2.1 transformers==5.26.0 accelerate==1.16.0 soundfile==0.14.0 \
        fastapi==0.165.1 "uvicorn==0.38.0" python-multipart==0.0.20 \
 && pip uninstall -y kernels

WORKDIR /desenhista
COPY servidor.py .
EXPOSE 8100
CMD ["python", "-m", "uvicorn", "servidor:app", "--host", "0.0.0.0", "--port", "8100"]

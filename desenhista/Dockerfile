# desenhista: OmniVoice BR-PT. Imagem própria (o OmniVoice pede transformers 5.x, incompatível com o qwen-tts do
# Voicebox). torch cu128 roda no driver 595 da cubo-render (testado em 04/12/2026).
# As bibliotecas vêm prontas da base (Dockerfile.base, montada no GitHub): aqui só entra o nosso código, então o
# deploy no servidor não refaz o torch nem acumula GBs de cache de build no disco.
FROM ghcr.io/davidborgesdavid/cubo-studio-desenhista-base:omnivoice-0.2.1

WORKDIR /desenhista
COPY servidor.py vozes.py ocioso.py ./
EXPOSE 8100
CMD ["python", "-m", "uvicorn", "servidor:app", "--host", "0.0.0.0", "--port", "8100"]

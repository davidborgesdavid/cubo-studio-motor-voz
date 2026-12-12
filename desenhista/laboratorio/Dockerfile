# Laboratório do motor de voz: as mesmas bibliotecas do desenhista (base do GitHub), rodando a rodada de testes na CPU.
FROM ghcr.io/davidborgesdavid/cubo-studio-desenhista-base:omnivoice-0.2.1
WORKDIR /desenhista
COPY vozes.py ocioso.py ./
COPY laboratorio/rodada_voz.py ./laboratorio/
CMD ["python", "/desenhista/laboratorio/rodada_voz.py"]

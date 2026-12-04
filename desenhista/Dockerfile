# desenhista: Qwen3-TTS VoiceDesign sobre a imagem do Voicebox (mesmo qwen-tts, torch e CUDA).
# A imagem base é a que o serviço voicebox deste compose constrói (image: cubo-studio-voicebox:v0.5.0).
# Num servidor novo, faça o primeiro deploy do voicebox antes (a imagem precisa existir no host).
FROM cubo-studio-voicebox:v0.5.0
WORKDIR /desenhista
COPY servidor.py .
EXPOSE 8100
CMD ["python", "-m", "uvicorn", "servidor:app", "--host", "0.0.0.0", "--port", "8100"]

# desenhista: Qwen3-TTS VoiceDesign sobre a imagem do Voicebox (mesmo qwen-tts, torch e CUDA).
# "voicebox" é o contexto adicional service:voicebox do docker-compose.yml: a imagem do serviço voicebox.
FROM voicebox
WORKDIR /desenhista
COPY servidor.py .
EXPOSE 8100
CMD ["python", "-m", "uvicorn", "servidor:app", "--host", "0.0.0.0", "--port", "8100"]

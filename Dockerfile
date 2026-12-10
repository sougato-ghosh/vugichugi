FROM python:3.12-slim

WORKDIR /app
COPY night_watch ./night_watch
COPY main.py ./main.py

ENV HOST=0.0.0.0
ENV PORT=8000
EXPOSE 8000

CMD ["python3", "main.py"]

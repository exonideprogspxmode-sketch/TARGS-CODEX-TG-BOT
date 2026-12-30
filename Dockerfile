FROM python:3.12-slim
RUN apt-get update && apt-get install -y --no-install-recommends nodejs npm php-cli bash openssh-client && rm -rf /var/lib/apt/lists/*
WORKDIR /app
COPY requirements.txt .
RUN pip install --no-cache-dir -r requirements.txt
COPY . .
EXPOSE 8080
# Mount a persistent volume on /data so users, coins and hosted bots survive redeploys
ENV DATA_DIR=/data
CMD ["python","main.py"]

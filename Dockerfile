FROM python:3.13-slim
WORKDIR /app
COPY requirements.txt .
RUN pip install --no-cache-dir -r requirements.txt
COPY maweb ./maweb
ENV PORT=8099
EXPOSE 8099
USER nobody
CMD ["python", "-m", "maweb"]

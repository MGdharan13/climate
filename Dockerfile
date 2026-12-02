FROM python:3.12-slim

WORKDIR /app
COPY . .

EXPOSE 8501
CMD ["python", "-m", "app"]


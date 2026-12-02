FROM python:3.12-slim
WORKDIR /app
COPY app/requirements.txt .
RUN pip install --no-cache-dir -r requirements.txt
COPY app/dashboard ./dashboard
COPY app/static ./static
COPY VERSION ./VERSION
ENV DASHBOARD_DATA=/data PYTHONUNBUFFERED=1
VOLUME /data
CMD ["uvicorn", "dashboard.main:app", "--host", "0.0.0.0", "--port", "8080", "--proxy-headers"]

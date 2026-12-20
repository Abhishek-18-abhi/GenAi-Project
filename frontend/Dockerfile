FROM python:3.12-slim
WORKDIR /srv
COPY requirements.txt .
RUN pip install --no-cache-dir -r requirements.txt && useradd -m reader
COPY pages pages
COPY assets assets
COPY components components
COPY utils utils
COPY app.py .
USER reader
CMD ["sh","-c","exec streamlit run app.py --server.address 0.0.0.0 --server.port ${PORT:-8501} --server.headless true --browser.gatherUsageStats false"]

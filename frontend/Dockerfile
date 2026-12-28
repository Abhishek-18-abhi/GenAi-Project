FROM python:3.12-slim
WORKDIR /srv
COPY frontend/requirements.txt .
RUN pip install --no-cache-dir -r requirements.txt && useradd -m reader
COPY frontend/.streamlit .streamlit
COPY frontend/pages pages
COPY frontend/assets assets
COPY frontend/components components
COPY frontend/utils utils
COPY frontend/app.py .
COPY public/privacy.html public/terms.html /public/
USER reader
CMD ["sh","-c","exec streamlit run app.py --server.address 0.0.0.0 --server.port ${PORT:-8501} --server.headless true --browser.gatherUsageStats false"]

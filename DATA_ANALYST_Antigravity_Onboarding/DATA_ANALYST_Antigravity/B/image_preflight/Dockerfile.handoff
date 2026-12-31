FROM python:3.13-slim-bookworm
ENV PYTHONUNBUFFERED=1 PYTHONDONTWRITEBYTECODE=1 OMP_THREAD_LIMIT=1 TESSDATA_PREFIX=/usr/share/tesseract-ocr/5/tessdata
RUN apt-get update && apt-get install -y --no-install-recommends tesseract-ocr tesseract-ocr-vie tesseract-ocr-eng && rm -rf /var/lib/apt/lists/*
WORKDIR /app
COPY requirements.txt .
RUN pip install --no-cache-dir -r requirements.txt && useradd -r -u 10001 ocr \
    && pip check \
    && python -c "import pypdfium2 as p; from importlib.metadata import distribution; assert str(p.PYPDFIUM_INFO)=='5.15.2'; assert str(p.PDFIUM_INFO)=='159.0.8149.0@sourcebuild-toolchained'; assert any('/licenses/' in str(f) for f in distribution('pypdfium2').files); print(p.PYPDFIUM_INFO,p.PDFIUM_INFO)" \
    && tesseract --version && dpkg -l "tesseract*" && pip freeze
COPY app.py page_ocr.py coordinate_binder.py ./
USER 10001
CMD ["sh","-c","exec uvicorn app:app --host 0.0.0.0 --port ${PORT:-10000} --workers 1 --no-access-log --limit-concurrency 8"]

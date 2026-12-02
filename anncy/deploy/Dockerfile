FROM python:3.12-slim
ENV PYTHONDONTWRITEBYTECODE=1 PYTHONUNBUFFERED=1
WORKDIR /app
COPY backend/requirements.txt .
RUN pip install --no-cache-dir -r requirements.txt && useradd --create-home anncy
COPY --chown=anncy:anncy backend/app ./app
COPY --chown=anncy:anncy backend/scripts/install_translation_models.py ./scripts/install_translation_models.py
RUN python scripts/install_translation_models.py && chown -R anncy:anncy /app/.translation-models
USER anncy
EXPOSE 8000
CMD ["uvicorn", "app.main:app", "--host", "0.0.0.0", "--port", "8000", "--no-proxy-headers"]

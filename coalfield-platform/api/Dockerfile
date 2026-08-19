FROM python:3.12-slim

# Run as a non-root user. Trivially cheap here, and the first thing any
# container security scan will flag if it is missing.
RUN useradd --create-home --uid 10001 appuser

WORKDIR /app

COPY requirements.txt .
RUN pip install --no-cache-dir -r requirements.txt

COPY main.py prospectivity.py ./

USER appuser
EXPOSE 8000
CMD ["uvicorn", "main:app", "--host", "0.0.0.0", "--port", "8000"]

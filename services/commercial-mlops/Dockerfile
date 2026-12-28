# Selia commercial MLOps API (C12). Layers the tenant-scoped commercial package on top of the academic image
# WITHOUT rebuilding or retagging it: selia-mlops-api:1.0.0 stays byte-identical for the frozen academic stack.
#   docker build -t selia-commercial-mlops-api:1.1.0 services/commercial-mlops
FROM selia-mlops-api:1.0.0

USER root
COPY selia_commercial_ml /app/commercial/selia_commercial_ml
ENV PYTHONPATH=/app/commercial
RUN chown -R mlops:mlops /app/commercial
USER mlops

EXPOSE 8090
CMD ["uvicorn", "selia_commercial_ml.app:app", "--host", "0.0.0.0", "--port", "8090"]

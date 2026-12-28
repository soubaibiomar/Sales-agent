"""Selia commercial predictive intelligence (C12): tenant-scoped training, registry and explainable serving.

Runs only in the isolated `selia-commercial-mlops` stack (MLflow :5055, API :8092). It layers on top of the
academic image without modifying it: the academic package is imported read-only for the legacy synthetic
bootstrap endpoints and the MLflow artifact-integrity helpers.
"""
__version__ = "1.1.0"

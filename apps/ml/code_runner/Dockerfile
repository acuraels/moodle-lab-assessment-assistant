# Reuse the locally built Python image; no model, documents, or host mounts.
ARG BASE_IMAGE=moodle-lab-assessment-ml:latest
FROM ${BASE_IMAGE}
USER root
COPY apps/ml/ml_service/code_harness.py apps/ml/ml_service/code_policy.py /sandbox/
RUN chmod -R a-w /sandbox
USER 65534:65534
WORKDIR /tmp
ENTRYPOINT ["/usr/local/bin/python", "-I", "-B", "-S", "/sandbox/code_harness.py"]

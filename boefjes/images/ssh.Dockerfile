FROM openkat/boefje-base:latest

ARG OCI_IMAGE=docker.underdark.nl/librekat/openkat-ssh:latest
ENV OCI_IMAGE=$OCI_IMAGE

USER root
RUN apt-get update && apt-get install -y --no-install-recommends openssh-client && rm -rf /var/lib/apt/lists/*
USER nonroot

COPY --chown=nonroot boefjes/plugins/kat_cve_2023_34039 boefjes/plugins/kat_cve_2023_34039
COPY --chown=nonroot boefjes/plugins/__init__.py boefjes/plugins/__init__.py
COPY --chown=nonroot boefjes/__init__.py boefjes/__init__.py

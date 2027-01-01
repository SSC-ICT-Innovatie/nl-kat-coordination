# PLAYWRIGHT_VERSION pins the Playwright npm package and, via `playwright install`
# below, the browser it downloads. The base image is pinned by tag + digest so it
# is immutable and Dependabot-trackable (a plain tag can't be, see #3261). The
# digest is authoritative (Docker ignores the tag when a digest is present), so on
# a version bump update the base tag, the digest and PLAYWRIGHT_VERSION together.
ARG PLAYWRIGHT_VERSION=1.66.1
FROM mcr.microsoft.com/playwright:v1.66.1-noble@sha256:6e51ecafc37cbc4a35e851b5610767561f89e7f0de7d2e91032b74a24f854199

# Redeclare so the RUN below (a new build stage scope) can use it.
ARG PLAYWRIGHT_VERSION

# Install browsers into the path the runtime reads, not root's cache. Set before
# `playwright install` so a bumped PLAYWRIGHT_VERSION downloads the matching
# browser where capture actually looks for it, independent of what the base baked.
ENV PLAYWRIGHT_BROWSERS_PATH=/ms-playwright

RUN apt-get update && \
    apt-get install -y --no-install-recommends software-properties-common &&  \
    add-apt-repository ppa:deadsnakes/ppa -y &&  \
    apt-get update &&  \
    apt-get install -y --no-install-recommends python3.13 python3.13-venv && \
    python3.13 -m ensurepip --upgrade && \
    # Install the pinned Playwright and let IT fetch the exactly-matching browser.
    # Never use `npx playwright` at runtime: with no local package installed it
    # fetches the LATEST Playwright, which then wants a browser revision the image
    # never baked, so every capture fails on the next Playwright release (#3916).
    npm install -g "playwright@${PLAYWRIGHT_VERSION}" && \
    playwright install --with-deps chromium && \
    # Build-time guardrail (this image is built in CI): fail the build if the
    # installed Playwright is not the pinned version. -F: match a fixed string.
    playwright --version | grep -qF "Version ${PLAYWRIGHT_VERSION}" && \
    # Immutability (#5440): remove every package manager so nothing inside the
    # container can fetch or upgrade code at runtime — `npx playwright` pulling
    # the latest unpinned release is exactly how #3916 broke. The boefje only
    # needs `node` (playwright's shebang); keep the global playwright package.
    # Ask npm where it lives: the base image decides whether that is /usr or /usr/local.
    NODE_PREFIX="$(npm prefix -g)" && \
    (cd "${NODE_PREFIX}/bin" && rm -f npm npx yarn yarnpkg corepack) && \
    (cd "${NODE_PREFIX}/lib/node_modules" && rm -rf npm yarn corepack) && \
    rm -rf /root/.npm && \
    # The base image ships /ms-playwright world-writable so any user can install
    # browsers — strip the write bits so the nonroot runtime cannot download or
    # replace browser binaries either.
    chmod -R a-w /ms-playwright

ARG BOEFJES_API=http://boefje:8000
ENV BOEFJES_API=$BOEFJES_API
ENV PYTHONPATH=/app/boefje:/app

WORKDIR /app/boefje
RUN adduser --disabled-password --gecos '' nonroot
# Pinned to the versions boefjes/uv.lock resolves so rebuilds stay reproducible
# (#5440); bump them together with the lockfile. pip itself is uninstalled after
# use: it is only needed at build time, and shipping it would leave nonroot a
# working package manager plus its known advisories in the final image.
RUN --mount=type=cache,target=/root/.cache pip3 install "pip==26.2.2" &&  \
    pip3 install "httpx==0.28.1" "structlog==25.5.0" "pydantic==2.13.0" "jsonschema==4.26.0" "croniter==6.2.2" "click==8.3.2" && \
    python3.13 -m pip uninstall -y pip

# No user site-packages: without this anything dropped into ~/.local sorts ahead
# of dist-packages on sys.path and could shadow the pins above at runtime.
ENV PYTHONNOUSERSITE=1

USER nonroot

# Regression guard for #3916: launch the pinned browser exactly as the boefje
# runs it (as nonroot, from /ms-playwright) and take a real screenshot. A version
# drift, a browser installed to the wrong path, or a sandbox/permission problem
# fails the image build here instead of every capture at runtime. about:blank
# needs no network. The webpage-capture image is built in containerized_boefjes,
# so this runs in CI (its pull_request paths include this plugin).
RUN playwright screenshot about:blank /tmp/smoke.png && rm -f /tmp/smoke.png

# Regression guard for #5440: `rm -f` stays silent when the base image moves Node
# (Playwright 1.66 went from /usr to /usr/local), so check that they are really gone.
RUN for tool in npm npx yarn yarnpkg corepack; do \
        if command -v "$tool"; then echo "$tool is still in the image" >&2; exit 1; fi; \
    done

COPY ./boefjes/worker ./worker
COPY ./boefjes/logging.json logging.json

ENTRYPOINT ["/usr/bin/python3.13", "-m", "worker"]
CMD []

ARG OCI_IMAGE=docker.underdark.nl/librekat/openkat-webpage-capture:latest
ENV OCI_IMAGE=$OCI_IMAGE

COPY ./boefjes/plugins/kat_webpage_capture ./kat_webpage_capture

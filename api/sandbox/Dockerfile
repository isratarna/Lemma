# Image for the answer verifier's DockerSandbox (app/verifier/sandbox/docker.py).
#
# Build (from api/):   docker build -t marginalia-verifier:1 sandbox/
# Then set:            VERIFIER_SANDBOX=docker  (and VERIFIER_DOCKER_IMAGE if you use another tag)
#
# The image holds only the interpreter and the maths libraries. The bootstrap (audit hook,
# rlimits) and the program are passed at run time (`python -c ...`, program on stdin), so no
# application code is baked in. Containers are started with --network none --read-only
# --user nobody --cap-drop ALL and a tmpfs at /tmp; see DockerSandbox.command().
#
# Pins match api/requirements.txt so the dev (local) and production sandboxes compute the
# same numbers. For reproducible production builds, also pin the base image by digest:
#   FROM python:3.14.7-slim@sha256:<digest>
FROM python:3.14.7-slim

ENV PIP_NO_CACHE_DIR=1 \
    PIP_DISABLE_PIP_VERSION_CHECK=1 \
    PYTHONDONTWRITEBYTECODE=1

RUN pip install \
        numpy==2.5.5 \
        scipy==1.18.1 \
        sympy==1.14.0 \
        mpmath==1.3.0 \
    # Precompile so the read-only container never needs to write .pyc files.
    && python -m compileall -q /usr/local/lib \
    # Nothing in the sandbox should be able to install packages.
    && pip uninstall -y pip setuptools wheel || true

USER nobody
WORKDIR /tmp
CMD ["python", "-I", "-c", "print('marginalia verifier sandbox')"]

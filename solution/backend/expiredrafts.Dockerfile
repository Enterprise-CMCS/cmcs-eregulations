# Dockerfile adapted for use on Lambda from Astral UV examples:
# https://docs.astral.sh/uv/guides/integration/aws-lambda/#using-uv-with-uv-pip

FROM ghcr.io/astral-sh/uv:0.9.22 AS uv

FROM public.ecr.aws/lambda/python:3.12 AS builder

ENV UV_COMPILE_BYTECODE=1
ENV UV_NO_INSTALLER_METADATA=1
ENV UV_LINK_MODE=copy

RUN --mount=from=uv,source=/uv,target=/bin/uv \
    --mount=type=cache,target=/root/.cache/uv \
    --mount=type=bind,source=uv.lock,target=uv.lock \
    --mount=type=bind,source=pyproject.toml,target=pyproject.toml \
    uv export --frozen --no-emit-workspace --no-dev --no-editable -o requirements.txt && \
    uv pip install -r requirements.txt --target "${LAMBDA_TASK_ROOT}"

FROM public.ecr.aws/lambda/python:3.12

COPY --from=builder ${LAMBDA_TASK_ROOT} ${LAMBDA_TASK_ROOT}

ARG BUILD_ID=env
ARG AL2023_RELEASE=2023.12.20261026
RUN dnf clean all && \
    dnf --releasever="${AL2023_RELEASE}" update -y pcre2 && \
    dnf clean all && \
    PCRE2_RELEASE="$(rpm -q --qf '%{RELEASE}' pcre2)" && \
    echo "PCRE2 release: ${PCRE2_RELEASE}" && \
    case "${PCRE2_RELEASE}" in \
        1.amzn2023.0.[5-9]|1.amzn2023.0.[1-9][0-9]*) ;; \
        *) echo "PCRE2 release ${PCRE2_RELEASE} is older than fixed 1.amzn2023.0.5" >&2; exit 1 ;; \
    esac && \
    echo "BUILD_ID is: ${BUILD_ID}"

COPY . ${LAMBDA_TASK_ROOT}/

CMD ["expiredrafts.handler"]

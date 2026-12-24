# syntax=docker/dockerfile:1.7
#
# Pumice 交付镜像（ADR-008 方案 C）。
#
# 默认栈不含 VLM 权重，权重走独立离线包；默认栈不含 GPL 系组件，渲染类组件在
# `render` 目标里，客户点名才装（ADR-009 细则 2）。
#
# 构建前提：联网机已按 scripts/fetch-artifacts.sh 备好 dist/wheels 与 dist/debs。
# 构建阶段断网（--network=none），只消费本地产物。

FROM python:3.13-slim AS runtime

ARG TARGETARCH
ARG DEBIAN_FRONTEND=noninteractive

ENV PYTHONUNBUFFERED=1 \
    PYTHONDONTWRITEBYTECODE=1 \
    PIP_NO_CACHE_DIR=1 \
    PIP_DISABLE_PIP_VERSION_CHECK=1

# 离线开关写死进镜像（ADR-008 细则 3）：默认禁出网
ENV HF_HUB_OFFLINE=1 \
    TRANSFORMERS_OFFLINE=1 \
    HF_HUB_DISABLE_TELEMETRY=1 \
    HF_HUB_DISABLE_UPDATE_CHECK=1 \
    HF_HUB_DISABLE_XET=1 \
    DO_NOT_TRACK=1 \
    SCARF_NO_ANALYTICS=1 \
    MINERU_TELEMETRY_DISABLED=1 \
    VLLM_NO_USAGE_STATS=1 \
    ORT_DISABLE_TELEMETRY=1 \
    UNSTRUCTURED_DISABLE_NOTICE=1

# 单一 artifacts 入口 + 写死的 tessdata 路径（ADR-008 细则 2/4）
ENV PUMICE_ARTIFACTS_PATH=/opt/pumice/artifacts \
    TESSDATA_PREFIX=/usr/share/tesseract-ocr/5/tessdata \
    PUMICE_LICENSE_WHITELIST=/opt/pumice/config/license-whitelist.json \
    PUMICE_AIRGAP=1 \
    PUMICE_DATA_DIR=/var/lib/pumice \
    PUMICE_HOST=0.0.0.0 \
    PUMICE_PORT=8000

# L0：系统二进制 + 字体。deb 是联网机拉好的依赖闭包，这里只解包，不联网
COPY dist/debs/${TARGETARCH}/ /var/cache/apt/archives/
RUN dpkg -i /var/cache/apt/archives/*.deb \
 && rm -rf /var/cache/apt/archives/* \
 && fc-cache -fv \
 && tesseract --list-langs | grep -q chi_sim

# L1：wheels —— 只吃本地产物（ADR-008 两段式构建）
COPY dist/wheels/${TARGETARCH}/ /wheels/
COPY pyproject.toml LICENSE /tmp/src/
COPY src/ /tmp/src/src/
RUN pip install --no-index --find-links=/wheels setuptools wheel \
 && pip install --no-index --find-links=/wheels --no-build-isolation /tmp/src \
 && pip uninstall -y setuptools wheel \
 && rm -rf /wheels /tmp/src

# L2：引擎代码已在 L1 装进 site-packages

# L3：权重目录。默认栈是空的——VLM 权重不进默认镜像（ADR-008 决策 1）
RUN mkdir -p "${PUMICE_ARTIFACTS_PATH}/tessdata" "${PUMICE_DATA_DIR}"

COPY config/license-whitelist.json /opt/pumice/config/license-whitelist.json
# OTel Collector 随离线交付物进镜像（ADR-010 决策 6）——它也是运行组件，
# 气隙里不能联网拉取。默认配置只本机收 OTLP（NFR-OFF-6）。
COPY config/observability/collector.yml /opt/pumice/config/observability/collector.yml
COPY dist/collector/${TARGETARCH}/otelcol /usr/local/bin/otelcol
RUN chmod 0755 /usr/local/bin/otelcol

# NFR-ISO-6：解析器以非特权用户运行，无写系统目录权限。
# 数据目录归属 pumice 用户；镜像其余部分保持 root 只读。
RUN groupadd --system --gid 10001 pumice \
 && useradd --system --uid 10001 --gid 10001 --home-dir /var/lib/pumice \
      --shell /usr/sbin/nologin pumice \
 && chown -R pumice:pumice "${PUMICE_DATA_DIR}" \
 && mkdir -p /tmp/pumice-work \
 && chown pumice:pumice /tmp/pumice-work

WORKDIR /opt/pumice
EXPOSE 8000
USER pumice:pumice
CMD ["pumice"]


# 例外组件镜像：LibreOffice（MPL-2.0）与 poppler（GPL-2.0-only）不在默认栈里，
# 客户点名才装（ADR-009 细则 2）。构建：--target render
FROM runtime AS render

ARG TARGETARCH
COPY dist/debs-exception/${TARGETARCH}/ /var/cache/apt/archives/
RUN set -eu; \
    if ! ls /var/cache/apt/archives/*.deb >/dev/null 2>&1; then \
      echo "缺少例外组件产物：先跑 scripts/fetch-artifacts.sh linux/${TARGETARCH} exception" >&2; \
      exit 1; \
    fi; \
    dpkg -i /var/cache/apt/archives/*.deb && rm -rf /var/cache/apt/archives/*

ENV PUMICE_ALLOW_EXCEPTION_PLUGINS=soffice-pdf,pdftotext


# 默认构建目标是 runtime：render 只在客户点名时用 --target render 单独构建
FROM runtime AS default

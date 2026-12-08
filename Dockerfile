# 内置 opencode 二进制，离线可用。
#
# 构建前必须把目标平台的二进制放到 vendor/opencode：
#   docker build -t evalkit:1.0 .
# 绝不在运行时下载（内网禁网）。

FROM python:3.11-slim

# 二进制由构建上下文提供；COPY 失败即构建失败，比运行时才炸好
COPY vendor/opencode /usr/local/bin/opencode
RUN chmod 0755 /usr/local/bin/opencode

RUN useradd --uid 10001 --create-home --shell /usr/sbin/nologin app

WORKDIR /srv
COPY requirements.txt ./
RUN pip install --no-cache-dir -r requirements.txt

COPY evalkit ./evalkit
COPY entrypoint.sh /usr/local/bin/entrypoint.sh

RUN chmod 0755 /usr/local/bin/entrypoint.sh \
    && mkdir -p /data/workspace /data/datasets \
    && chown -R 10001:10001 /data /srv

USER 10001

ENV PYTHONUNBUFFERED=1 \
    EVALKIT_BASE_URL=http://127.0.0.1:4096 \
    EVALKIT_WORKSPACE_ROOT=/data/workspace \
    EVALKIT_DATASET_ROOT=/data/datasets

EXPOSE 8000

ENTRYPOINT ["/usr/local/bin/entrypoint.sh"]
CMD ["api"]

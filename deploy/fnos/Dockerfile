FROM python:3.12-slim-trixie

ENV PYTHONDONTWRITEBYTECODE=1 PYTHONUNBUFFERED=1 HOME=/config TZ=Asia/Shanghai TOOL_UNRAR_CONTAINER=1
WORKDIR /app

# RAR 解码插件来自 Debian 官方 non-free 仓库，避免容器只能处理 ZIP 和 7z。
RUN sed -i 's/^Components: main$/Components: main non-free/' /etc/apt/sources.list.d/debian.sources \
    && apt-get update \
    && apt-get install -y --no-install-recommends 7zip 7zip-rar ca-certificates tzdata tesseract-ocr tesseract-ocr-chi-sim tesseract-ocr-eng \
    && rm -rf /var/lib/apt/lists/*

COPY requirements.txt /app/requirements.txt
RUN pip install --no-cache-dir -r /app/requirements.txt
COPY tool_unrar /app/tool_unrar
# 单独提供 SSH 上传用的静态工具，本地解压继续使用系统安装的 7-Zip。
COPY 7zzs /app/ssh-assets/7zzs

EXPOSE 8765
HEALTHCHECK --interval=30s --timeout=5s --start-period=30s --retries=3 \
    CMD ["python", "-m", "tool_unrar.nas", "--health-check"]
ENTRYPOINT ["python", "-m", "tool_unrar.nas"]

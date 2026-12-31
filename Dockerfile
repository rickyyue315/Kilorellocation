# KiLo 庫存調貨建議系統 — 通用 Docker 映像（選用）
# 注意：Streamlit Community Cloud（share.streamlit.io）不使用 Dockerfile，
#       本檔僅保留給自架或其他容器主機（Railway / Render / VPS…）備用。
# 鎖定 Python 版本（3.13，與本機開發一致）；套件在 3.11–3.14 皆有預編譯 wheel，
# 若要用其他版本可自行調整（Streamlit Community Cloud 不使用此檔）。
FROM python:3.13-slim

# 效能與穩定性：停用位元組碼快取（容器內不需要）、管線輸出即時 flush、限制 glibc arena 數減少 RAM 碎片
ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    PIP_NO_CACHE_DIR=1 \
    PIP_DISABLE_PIP_VERSION_CHECK=1 \
    MALLOC_ARENA_MAX=2

WORKDIR /app

# 先僅複製依賴檔，利用 Docker layer cache 加速重建
COPY requirements.txt runtime.txt ./

# 安裝依賴
RUN pip install --no-cache-dir -r requirements.txt

# 再複製應用程式碼（變動頻率較高）
COPY . .

# Streamlit 預設埠；若主機注入 PORT 環境變數則自動沿用
ENV STREAMLIT_SERVER_PORT=8501
EXPOSE 8501

# 明確啟動命令：監聽 0.0.0.0、headless、停用檔案監看（生產環境）
CMD ["sh", "-c", "exec streamlit run app.py --server.port=${PORT:-8501} --server.address=0.0.0.0 --server.headless=true --server.fileWatcherType=none --browser.gatherUsageStats=false"]

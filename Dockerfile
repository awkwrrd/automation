# --- build the React GUI ---
FROM node:22-alpine AS web
WORKDIR /web
COPY frontend/package.json frontend/package-lock.json ./
RUN npm ci --no-audit --no-fund
COPY frontend/ ./
RUN npm run build

# --- python API that also serves the GUI ---
# bookworm (Debian 12): Microsoft's SQL Server ODBC driver package is published for it
FROM python:3.13-slim-bookworm
# Microsoft ODBC Driver 18 for SQL Server (used by pyodbc for mssql+pyodbc:// URLs)
RUN apt-get update \
 && apt-get install -y --no-install-recommends curl gnupg ca-certificates \
 && curl -fsSL https://packages.microsoft.com/keys/microsoft.asc | gpg --dearmor -o /usr/share/keyrings/microsoft-prod.gpg \
 && curl -fsSL https://packages.microsoft.com/config/debian/12/prod.list -o /etc/apt/sources.list.d/mssql-release.list \
 && apt-get update \
 && ACCEPT_EULA=Y apt-get install -y --no-install-recommends msodbcsql18 unixodbc \
 && rm -rf /var/lib/apt/lists/* \
 && if ldd /opt/microsoft/msodbcsql18/lib64/libmsodbcsql-18.*.so* | grep "not found"; then \
      echo "SQL Server ODBC driver is missing libraries (above)"; exit 1; fi
WORKDIR /app/backend
COPY backend/requirements.txt .
RUN pip install --no-cache-dir -r requirements.txt pymysql
COPY backend/ .
COPY --from=web /web/dist /app/frontend/dist
EXPOSE 8000
CMD ["uvicorn", "app.main:app", "--host", "0.0.0.0", "--port", "8000"]

FROM python:3.11-slim

# Set build-time options and environment variables
ENV PYTHONUNBUFFERED=1 \
    PYTHONDONTWRITEBYTECODE=1 \
    PYTHONPATH=/app

WORKDIR /app

# Install system dependencies (both agent compilation headers and Reflex runtime utilities)
RUN apt-get update && apt-get install -y --no-install-recommends \
    gcc \
    libc-dev \
    curl \
    unzip \
    git \
    procps \
    && rm -rf /var/lib/apt/lists/*

# Install python packages
COPY requirements.txt .
RUN pip install --no-cache-dir --upgrade pip && \
    pip install --no-cache-dir -r requirements.txt

# Copy all source files
COPY . .

# Initialize Reflex (downloads Node.js and Bun internally)
RUN reflex init

# Expose ports for all container services
EXPOSE 8000
EXPOSE 8001
EXPOSE 3000
EXPOSE 8002

# Default command runs Reflex
CMD ["reflex", "run", "--backend-port", "8002", "--frontend-port", "3000"]

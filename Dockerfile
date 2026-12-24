FROM python:3.12-slim
WORKDIR /app
ENV PYTHONUNBUFFERED=1 TZ=Europe/Berlin
COPY requirements.txt .
# Streamlit is pinned: an unpinned install picked up whatever was newest at each nightly build.
RUN pip install --no-cache-dir -r requirements.txt "streamlit==1.68.0"
COPY . .
# The NAS mounts its own strategies/ and portfolios/ over these; the app adds new ones from here.
RUN mkdir presets && cp -r strategies portfolios presets/
# Reloads the page by itself if it stays blank (docker/watchdog.js).
RUN python docker/add_watchdog.py docker/watchdog.js
ARG GIT_SHA=
ENV APP_BUILD=$GIT_SHA
EXPOSE 8501
CMD ["streamlit", "run", "app.py", "--server.port=8501", "--server.address=0.0.0.0", "--browser.gatherUsageStats=false"]

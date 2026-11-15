FROM python:3.12-slim
WORKDIR /srv
COPY requirements.txt ./
RUN pip install --no-cache-dir -r requirements.txt
COPY . ./collectors
WORKDIR /srv
CMD ["python", "-m", "collectors.kcr_crawling", "--help"]

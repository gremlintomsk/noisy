FROM python:3.14-alpine
WORKDIR /
COPY requirements.txt .
# The runtime needs only the interpreter and the crawler's dependencies.
RUN python -m pip install --no-cache-dir -r requirements.txt \
    && python -m pip uninstall -y pip \
    && rm -rf /usr/local/lib/python3.14/ensurepip
COPY noisy.py config.json ./
USER 65534:65534
ENTRYPOINT ["python", "noisy.py"]
CMD ["--config", "config.json"]

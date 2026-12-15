FROM python:3.13-slim
RUN apt-get update && apt-get install -y --no-install-recommends openssh-client tzdata \
 && rm -rf /var/lib/apt/lists/* \
 && pip install --no-cache-dir "ansible-core>=2.18,<2.23" \
 && useradd -m -u 1000 panel && mkdir /veri && chown panel /veri
COPY --chown=root:root . /uygulama
USER panel
ENV VERI=/veri TZ=Europe/Istanbul HOME=/home/panel
EXPOSE 8080
CMD ["python3", "/uygulama/panel.py"]

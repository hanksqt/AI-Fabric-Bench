FROM python:3.14.11-slim-trixie
RUN apt-get update \
 && apt-get install -y --no-install-recommends iproute2 iputils-ping tcpdump ethtool procps \
 && rm -rf /var/lib/apt/lists/*
CMD ["sleep", "infinity"]

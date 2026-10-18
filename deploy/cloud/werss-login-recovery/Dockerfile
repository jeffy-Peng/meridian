FROM ghcr.io/rachelos/we-mp-rss@sha256:af771f21b3f7958a5dea16911fba050a6d7b92eac2fb2499c467c1b11f07ef34
COPY patch-login-status.py /tmp/patch-login-status.py
RUN /app/env_x86_64/bin/python3 /tmp/patch-login-status.py
LABEL meridian.hotfix="persisted-wechat-login-status"

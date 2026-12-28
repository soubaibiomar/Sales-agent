# SELIA web interface: static files behind a non-root Nginx that also proxies the API.
# The interface is plain HTML, CSS and JavaScript, so there is nothing to compile and no Node stage.
#
# Pinned by digest: stable-alpine, Nginx 1.30.9, published 2026-12-21. To update it:
#   docker buildx imagetools inspect nginx/nginx-unprivileged:stable-alpine
FROM nginx/nginx-unprivileged:stable-alpine@sha256:b21a4fb0c5ab736b3f6f6f268d1b99880a1e5b3d45bab58791280ec317aaa25d
LABEL org.opencontainers.image.title="selia-frontend" \
      org.opencontainers.image.source="https://github.com/soubaibiomar/Sales-agent"
# Owned by root and read-only for the server process.
COPY infra/frontend/nginx.conf /etc/nginx/nginx.conf
COPY src/frontend /usr/share/nginx/html/app
USER 101:101
RUN ["nginx", "-t"]
EXPOSE 8080
HEALTHCHECK --interval=15s --timeout=3s --start-period=5s --retries=3 \
  CMD ["wget", "-q", "-O", "/dev/null", "http://127.0.0.1:8080/app/login.html"]
# The base image's entrypoint edits its default site, which a read-only container forbids and this one does not use.
ENTRYPOINT ["nginx", "-g", "daemon off;"]
CMD []

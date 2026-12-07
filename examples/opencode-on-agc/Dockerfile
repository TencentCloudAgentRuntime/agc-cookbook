ARG OPENCODE_BASE=ghcr.io/anomalyco/opencode:2.4.5@sha256:43f16071bfdb76c734c30d9b93d56cbfd6702846f821ac28ada5d2dc386ba15a
ARG GIT_BASE=docker.io/alpine/git:2.52.0@sha256:4a0e72d49596a1f5d3701aeedafdadc5c0da4062be4657c7bdc4017387f591cc
FROM ${OPENCODE_BASE} AS opencode
FROM ${GIT_BASE}
USER root
COPY LICENSE-opencode.txt /usr/share/licenses/opencode/LICENSE
COPY --from=opencode /usr/local/bin/opencode /usr/local/bin/opencode
COPY --from=opencode /usr/lib/libgcc_s.so.1 /usr/lib/libstdc++.so* /usr/local/lib/opencode/
ENV LD_LIBRARY_PATH=/usr/local/lib/opencode
RUN addgroup -g 1000 opencode && adduser -D -u 1000 -G opencode opencode
USER 1000:1000
WORKDIR /workspace
ENTRYPOINT ["opencode"]

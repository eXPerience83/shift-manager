# Rebuild the unchanged upstream gosu source with a supported Go compiler.
FROM golang:1.27.5-trixie@sha256:0927a69e8e51ee2a7c8a9eebd81faf0dc9b363f3192a7e84f8c9b41635565f3c AS gosu-builder
ENV CGO_ENABLED=0 GOTOOLCHAIN=local GOPROXY=https://proxy.golang.org GOSUMDB=sum.golang.org
WORKDIR /src/gosu
# Reviewed upstream 1.20 tag and commit; update both together after provenance/license review.
RUN git init . \
    && git fetch --depth=1 https://github.com/tianon/gosu.git refs/tags/1.20:refs/tags/1.20 \
    && git checkout --detach refs/tags/1.20 \
    && test "$(git rev-parse HEAD)" = "29b939aa5bd4dc588af765b8248f6e39150d2565" \
    && go mod download \
    && go mod verify
RUN --network=none go build -mod=readonly -trimpath -buildvcs=true -ldflags '-d -w' -o /out/gosu . \
    && go version -m /out/gosu \
    && /out/gosu --version \
    && mkdir -p /out/notices/gosu /out/notices/go /out/notices/moby-user /out/notices/x-sys \
    && cp LICENSE /out/notices/gosu/ \
    && cp /usr/local/go/LICENSE /out/notices/go/ \
    && cp "$(go env GOMODCACHE)/github.com/moby/sys/user@v0.4.1/LICENSE" /out/notices/moby-user/ \
    && cp "$(go env GOMODCACHE)/golang.org/x/sys@v0.1.0/LICENSE" /out/notices/x-sys/ \
    && for file in NOTICE PATENTS; do \
         if [ -f "$file" ]; then cp "$file" /out/notices/gosu/; fi; \
         if [ -f "/usr/local/go/$file" ]; then cp "/usr/local/go/$file" /out/notices/go/; fi; \
         if [ -f "$(go env GOMODCACHE)/github.com/moby/sys/user@v0.4.1/$file" ]; then cp "$(go env GOMODCACHE)/github.com/moby/sys/user@v0.4.1/$file" /out/notices/moby-user/; fi; \
         if [ -f "$(go env GOMODCACHE)/golang.org/x/sys@v0.1.0/$file" ]; then cp "$(go env GOMODCACHE)/golang.org/x/sys@v0.1.0/$file" /out/notices/x-sys/; fi; \
       done

FROM postgres:19.0-trixie@sha256:4ea94de574c17f0372722806c949757050fbb1cd7648410fe45d6bba275cc00e
# Keep the official entrypoint, PGDATA, user and database engine unchanged.
# Use the same signed dated archives as the application image.
RUN --mount=type=bind,from=gosu-builder,source=/etc/ssl/certs/ca-certificates.crt,target=/tmp/shift-ca-certificates.crt,ro \
    printf '%s\n' \
      'deb [signed-by=/usr/share/keyrings/debian-archive-keyring.gpg check-valid-until=no] https://snapshot.debian.org/archive/debian/20261129T220000Z/ trixie main' \
      'deb [signed-by=/usr/share/keyrings/debian-archive-keyring.gpg check-valid-until=no] https://snapshot.debian.org/archive/debian/20261129T220000Z/ trixie-updates main' \
      'deb [signed-by=/usr/share/keyrings/debian-archive-keyring.gpg check-valid-until=no] https://snapshot.debian.org/archive/debian-security/20261216T080000Z/ trixie-security main' \
      > /tmp/shift-snapshot.list \
    && apt-get -o Acquire::https::CaInfo=/tmp/shift-ca-certificates.crt -o Dir::Etc::sourcelist=/tmp/shift-snapshot.list -o Dir::Etc::sourceparts=- -o APT::Update::Error-Mode=any update \
    && apt-get -o Acquire::https::CaInfo=/tmp/shift-ca-certificates.crt -o Dir::Etc::sourcelist=/tmp/shift-snapshot.list -o Dir::Etc::sourceparts=- install -y --no-install-recommends libzstd1=1.5.7+dfsg-1+deb13u1 zstd=1.5.7+dfsg-1+deb13u1 \
         libc6=2.41-12+deb13u6 libc-bin=2.41-12+deb13u6 libc-l10n=2.41-12+deb13u6 locales=2.41-12+deb13u6 \
         libssl3t64=3.5.10-1~deb13u1 openssl=3.5.10-1~deb13u1 openssl-provider-legacy=3.5.10-1~deb13u1 \
         login.defs=1:4.17.5-0+deb13u1 passwd=1:4.17.5-0+deb13u1 \
    && rm -f /tmp/shift-snapshot.list \
    && rm -rf /var/lib/apt/lists/*
COPY --from=gosu-builder /out/gosu /usr/local/bin/gosu
COPY --from=gosu-builder /out/notices/ /usr/local/share/doc/shift-gosu/
RUN gosu --version \
    && test "$(gosu postgres id -u)" = "$(id -u postgres)" \
    && test "$(gosu postgres id -g)" = "$(id -g postgres)"

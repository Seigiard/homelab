FROM stashapp/stash:v0.32.1 AS upstream

# Alpine 3.25's Mesa requires DRM 3.59. The host kernel 6.8 provides 3.57.
# Keep the upstream Alpine 3.23 runtime until the host supports the newer driver.
FROM stashapp/stash:v0.31.1
RUN apk upgrade --no-cache && apk add --no-cache mesa-va-gallium
COPY --from=upstream /usr/bin/stash /usr/bin/stash

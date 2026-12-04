FROM alpine:3.22
RUN apk add --no-cache sqlite findutils tzdata
COPY dump.sh /usr/local/bin/dump.sh
ENTRYPOINT ["/bin/sh", "/usr/local/bin/dump.sh"]

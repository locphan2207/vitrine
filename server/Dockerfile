# The website. Build it from the repository root: docker build -f server/Dockerfile .
FROM golang:1.27.5-alpine@sha256:8a75a689dd0c842764e6df05ff6d8a06fd2c2824f3668352f747bef28e6b39fa AS build
WORKDIR /src
COPY server/go.mod server/main.go ./
RUN CGO_ENABLED=0 go build -trimpath -ldflags="-s -w" -o /server .

# An empty image: only the server and the page, with no shell or system packages to keep up to date.
FROM scratch
COPY --from=build /server /server
COPY site/index.html /index.html
ENV PAGE_FILE=/index.html
USER 65532:65532
EXPOSE 8080
ENTRYPOINT ["/server"]

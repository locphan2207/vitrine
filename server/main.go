// The website server. It answers for the page, items.json, robots.txt and the collector's photos.
// Everything else is "not found", so a file that shouldn't be public stays private even if it
// ends up in the stories folder.
package main

import (
	"bytes"
	"context"
	"crypto/sha256"
	"errors"
	"fmt"
	"io"
	"io/fs"
	"log"
	"net/http"
	"os"
	"os/signal"
	"path"
	"regexp"
	"syscall"
	"time"
)

const (
	defaultPort    = "8080"
	defaultStories = "/stories"
	defaultPage    = "../site/index.html"

	robots = "User-agent: *\nDisallow: /img/\n"

	readWait = 10 * time.Second // then the visitor gets an error
	stopWait = 8 * time.Second  // Cloud Run allows 10 seconds to stop
	maxReads = 64               // files being opened at once; a stuck one holds a thread
)

// collect.py names a photo by the first 10 hex characters of a SHA-1.
var photoPath = regexp.MustCompile(`\A/img/[0-9a-f]{10}(-big)?\.jpg\z`)

type site struct {
	page  []byte
	open  func(name string) (io.ReadSeekCloser, time.Time, error)
	wait  time.Duration
	reads chan struct{}
}

func newSite(page []byte, dir string) *site {
	return &site{
		page:  page,
		open:  func(name string) (io.ReadSeekCloser, time.Time, error) { return openIn(dir, name) },
		wait:  readWait,
		reads: make(chan struct{}, maxReads),
	}
}

func (s *site) ServeHTTP(w http.ResponseWriter, r *http.Request) {
	w.Header().Set("X-Content-Type-Options", "nosniff")
	if r.Method != http.MethodGet && r.Method != http.MethodHead {
		w.Header().Set("Allow", "GET, HEAD")
		refuse(w, http.StatusMethodNotAllowed, "method not allowed")
		return
	}
	// The path as it was sent, not decoded or tidied, so an encoded or climbing path never matches.
	switch p := r.URL.EscapedPath(); {
	case p == "/" || p == "/index.html":
		sendText(w, r, "text/html; charset=utf-8", s.page)
	case p == "/robots.txt":
		sendText(w, r, "text/plain; charset=utf-8", []byte(robots))
	case p == "/items.json" || photoPath.MatchString(p):
		s.sendStory(w, r, p[1:])
	default:
		refuse(w, http.StatusNotFound, "not found")
	}
}

// sendStory sends items.json or a photo from the stories folder.
func (s *site) sendStory(w http.ResponseWriter, r *http.Request, name string) {
	got, err := s.load(r.Context(), name)
	if errors.Is(err, fs.ErrNotExist) {
		refuse(w, http.StatusNotFound, "not found")
		return
	}
	if err != nil {
		if r.Context().Err() == nil { // otherwise the visitor left
			log.Printf("%s: %v", name, err)
		}
		refuse(w, http.StatusServiceUnavailable, "try again soon")
		return
	}
	defer got.file.Close()
	if name == "items.json" {
		sendText(w, r, "application/json", got.text)
		return
	}
	w.Header().Set("Content-Type", "image/jpeg")
	w.Header().Set("Cache-Control", "public, max-age=86400")
	http.ServeContent(w, r, "", got.changed, got.file) // straight from the file, a piece at a time
}

type loaded struct {
	file    io.ReadSeekCloser
	changed time.Time
	text    []byte // items.json only
	err     error
}

// load opens a file and makes sure it can be read, before any answer is sent. A stuck read can't
// be stopped, so it is left behind and still counts towards maxReads until it ends.
func (s *site) load(ctx context.Context, name string) (loaded, error) {
	ctx, cancel := context.WithTimeout(ctx, s.wait)
	defer cancel()
	select {
	case s.reads <- struct{}{}:
	case <-ctx.Done():
		return loaded{}, ctx.Err()
	}
	done := make(chan loaded)
	go func() {
		defer func() { <-s.reads }()
		got := s.read(name)
		select {
		case done <- got:
		case <-ctx.Done():
			if got.err == nil {
				got.file.Close()
			}
		}
	}()
	select {
	case got := <-done:
		return got, got.err
	case <-ctx.Done():
		return loaded{}, ctx.Err()
	}
}

func (s *site) read(name string) (got loaded) {
	defer func() {
		if p := recover(); p != nil {
			got = loaded{err: fmt.Errorf("crashed: %v", p)}
		}
	}()
	got.file, got.changed, got.err = s.open(name)
	if got.err != nil {
		return got
	}
	if name == "items.json" {
		got.text, got.err = io.ReadAll(got.file)
	} else if _, got.err = io.ReadFull(got.file, make([]byte, 1)); got.err == nil {
		_, got.err = got.file.Seek(0, io.SeekStart)
	}
	if got.err != nil {
		got.file.Close()
	}
	return got
}

// openIn opens a normal file in the folder. Links are "not found", wherever they lead.
func openIn(dir, name string) (io.ReadSeekCloser, time.Time, error) {
	var never time.Time
	root, err := os.OpenRoot(dir) // each time, so the folder may appear later
	if err != nil {
		return nil, never, err
	}
	defer root.Close()
	if parent := path.Dir(name); parent != "." {
		if info, err := root.Lstat(parent); err != nil {
			return nil, never, err
		} else if !info.IsDir() {
			return nil, never, fs.ErrNotExist
		}
	}
	info, err := root.Lstat(name)
	if err != nil {
		return nil, never, err
	}
	if !info.Mode().IsRegular() {
		return nil, never, fs.ErrNotExist
	}
	file, err := root.Open(name)
	if err != nil {
		return nil, never, err
	}
	return file, info.ModTime(), nil
}

// sendText sends something the browser must check every time. The tag comes from the text itself,
// so any change counts, and every running copy of the server gives the same one.
func sendText(w http.ResponseWriter, r *http.Request, kind string, text []byte) {
	w.Header().Set("Content-Type", kind)
	w.Header().Set("Cache-Control", "no-cache")
	w.Header().Set("ETag", fmt.Sprintf(`"%x"`, sha256.Sum256(text)))
	http.ServeContent(w, r, "", time.Time{}, bytes.NewReader(text))
}

func refuse(w http.ResponseWriter, status int, text string) {
	w.Header().Set("Cache-Control", "no-store")
	http.Error(w, text, status)
}

func newServer(s *site) *http.Server {
	return &http.Server{
		Handler:                      s,
		DisableGeneralOptionsHandler: true, // so "OPTIONS *" is refused like the rest
		ReadHeaderTimeout:            10 * time.Second,
		WriteTimeout:                 5 * time.Minute,
		ErrorLog:                     log.New(io.Discard, "", 0), // its messages name visitors' addresses
	}
}

func setting(name, otherwise string) string {
	if v := os.Getenv(name); v != "" {
		return v
	}
	return otherwise
}

func main() {
	page, err := os.ReadFile(setting("PAGE_FILE", defaultPage))
	if err != nil {
		log.Fatal(err)
	}
	srv := newServer(newSite(page, setting("STORIES_DIR", defaultStories)))
	srv.Addr = ":" + setting("PORT", defaultPort)

	stop, cancel := signal.NotifyContext(context.Background(), syscall.SIGTERM, os.Interrupt)
	defer cancel()
	failed := make(chan error, 1)
	go func() { failed <- srv.ListenAndServe() }()
	log.Printf("listening on %s", srv.Addr)
	select {
	case err := <-failed:
		log.Fatal(err)
	case <-stop.Done():
	}
	ctx, done := context.WithTimeout(context.Background(), stopWait)
	defer done()
	if err := srv.Shutdown(ctx); err != nil {
		log.Printf("stopped before every answer was sent: %v", err)
	}
}

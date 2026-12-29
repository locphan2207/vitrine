package main

import (
	"bufio"
	"bytes"
	"errors"
	"fmt"
	"io"
	"log"
	"net"
	"net/http"
	"net/http/httptest"
	"os"
	"os/exec"
	"path/filepath"
	"runtime"
	"strings"
	"sync"
	"syscall"
	"testing"
	"time"
)

const (
	pageText = "<!DOCTYPE html><title>Vitrine</title>"
	shown    = "0123456789" // a shown story's id, in the collector's form
	held     = "abcdef0123" // a story that is not shown
	secret   = "SECRET"     // in every file that must never be served
)

// Run as a child process, this file is the real server, so signals and settings are tested for real.
func TestMain(m *testing.M) {
	if os.Getenv("RUN_SERVER") == "1" {
		main()
		return
	}
	log.SetOutput(io.Discard)
	os.Exit(m.Run())
}

func write(t *testing.T, name, text string) {
	t.Helper()
	if err := os.MkdirAll(filepath.Dir(name), 0o755); err != nil {
		t.Fatal(err)
	}
	if err := os.WriteFile(name, []byte(text), 0o644); err != nil {
		t.Fatal(err)
	}
}

// standIn makes a stories folder that also holds everything the website must keep back.
func standIn(t *testing.T) string {
	bucket := t.TempDir()
	dir := filepath.Join(bucket, "stories")
	write(t, dir+"/items.json", `[{"id":"`+shown+`"}]`)
	write(t, dir+"/img/"+shown+".jpg", "small photo")
	write(t, dir+"/img/"+shown+"-big.jpg", "large photo")
	for _, root := range []string{bucket, dir} { // next to the folder, and wrongly inside it
		write(t, root+"/held/items.json", secret)
		write(t, root+"/held/sites.json", secret)
		write(t, root+"/held/img/"+held+".jpg", secret)
		write(t, root+"/rejected.json", secret)
		write(t, root+"/removed.json", secret)
	}
	for _, name := range []string{".env", ".items.json", "items.json.bak", "img/.hidden.jpg", "img/items.json",
		"img/" + held + ".png", "img/" + held + "-huge.jpg", "img/" + held + ".jpg.bak", "img/ABCDEF0123.jpg",
		"img/abcdef012.jpg", "img/abcdef01234.jpg", "img/ghijklmnop.jpg", "img/ig-" + held + ".jpg", "img/sub/" + held + ".jpg"} {
		write(t, dir+"/"+name, secret)
	}
	return dir
}

func serve(t *testing.T, s *site) *httptest.Server {
	t.Helper()
	srv := httptest.NewUnstartedServer(nil)
	srv.Config = newServer(s)
	srv.Start()
	t.Cleanup(srv.Close)
	return srv
}

func start(t *testing.T, dir string) *httptest.Server {
	return serve(t, newSite([]byte(pageText), dir))
}

func do(t *testing.T, method, url string, header ...string) (*http.Response, string) {
	t.Helper()
	req, err := http.NewRequest(method, url, nil)
	if err != nil {
		t.Fatal(err)
	}
	for i := 0; i < len(header); i += 2 {
		req.Header.Set(header[i], header[i+1])
	}
	res, err := http.DefaultClient.Do(req)
	if err != nil {
		t.Fatal(err)
	}
	defer res.Body.Close()
	body, err := io.ReadAll(res.Body)
	if err != nil {
		t.Fatal(err)
	}
	return res, string(body)
}

// raw sends a request line exactly as written. Normal clients tidy up paths first.
func raw(t *testing.T, srv *httptest.Server, line string) (*http.Response, string) {
	t.Helper()
	c, err := net.Dial("tcp", srv.Listener.Addr().String())
	if err != nil {
		t.Fatal(err)
	}
	defer c.Close()
	c.SetDeadline(time.Now().Add(5 * time.Second))
	fmt.Fprintf(c, "%s HTTP/1.1\r\nHost: test\r\nConnection: close\r\n\r\n", line)
	res, err := http.ReadResponse(bufio.NewReader(c), nil)
	if err != nil {
		t.Fatalf("%q: %v", line, err)
	}
	body, _ := io.ReadAll(res.Body)
	return res, string(body)
}

func want(t *testing.T, res *http.Response, status int, cache string) {
	t.Helper()
	if res.StatusCode != status {
		t.Errorf("status %d, want %d", res.StatusCode, status)
	}
	if got := res.Header.Get("Cache-Control"); got != cache {
		t.Errorf("Cache-Control %q, want %q", got, cache)
	}
	if got := res.Header.Get("X-Content-Type-Options"); got != "nosniff" {
		t.Errorf("X-Content-Type-Options %q", got)
	}
	for _, h := range []string{"Server", "X-Powered-By"} {
		if got := res.Header.Get(h); got != "" {
			t.Errorf("%s banner %q", h, got)
		}
	}
}

func TestServesWhatThePageNeeds(t *testing.T) {
	srv := start(t, standIn(t))
	for _, c := range []struct{ path, kind, cache, body string }{
		{"/", "text/html; charset=utf-8", "no-cache", pageText},
		{"/index.html", "text/html; charset=utf-8", "no-cache", pageText},
		{"/?from=mail", "text/html; charset=utf-8", "no-cache", pageText},
		{"/items.json", "application/json", "no-cache", `[{"id":"` + shown + `"}]`},
		{"/robots.txt", "text/plain; charset=utf-8", "no-cache", "User-agent: *\nDisallow: /img/\n"},
		{"/img/" + shown + ".jpg", "image/jpeg", "public, max-age=86400", "small photo"},
		{"/img/" + shown + "-big.jpg", "image/jpeg", "public, max-age=86400", "large photo"},
	} {
		t.Run(c.path, func(t *testing.T) {
			for _, method := range []string{"GET", "HEAD"} {
				res, body := do(t, method, srv.URL+c.path)
				want(t, res, 200, c.cache)
				if got := res.Header.Get("Content-Type"); got != c.kind {
					t.Errorf("Content-Type %q, want %q", got, c.kind)
				}
				if res.ContentLength != int64(len(c.body)) {
					t.Errorf("%s Content-Length %d, want %d", method, res.ContentLength, len(c.body))
				}
				if method == "GET" && body != c.body || method == "HEAD" && body != "" {
					t.Errorf("%s body %q", method, body)
				}
			}
		})
	}
}

func TestEverythingElseIsNotFound(t *testing.T) {
	srv := start(t, standIn(t))
	photo := held + ".jpg"
	for _, path := range []string{
		// kept back
		"/held", "/held/", "/held/items.json", "/held/sites.json", "/held/img/" + photo, "/rejected.json", "/sites.json",
		"/removed.json", "/../removed.json", "/img/../removed.json", "/img/../../removed.json", "/%2e%2e/removed.json", "/..%2fremoved.json",
		"/%252e%252e/removed.json", `/..\removed.json`, "/removed.json%00.jpg",
		"/img/" + photo,
		// folder lists, dotfiles, near misses
		"/img", "/img/", "/.env", "/.items.json", "/items.json.bak", "/items.json/", "/index.html/", "/ITEMS.JSON", "/favicon.ico",
		"/img/.hidden.jpg", "/img/items.json", "/img/" + held + ".png", "/img/" + held + "-huge.jpg", "/img/" + photo + ".bak",
		"/img/ABCDEF0123.jpg", "/img/abcdef012.jpg", "/img/abcdef01234.jpg", "/img/ghijklmnop.jpg", "/img/ig-" + photo, "/img/sub/" + photo,
		"/img/" + shown + ".jpg/", "/img/" + shown + ".JPG", "/img/" + shown + ".jpg%0a", "/img/" + shown + "-big-big.jpg",
		// climbing out, plain, encoded and encoded twice
		"/../rejected.json", "/img/../rejected.json", "/img/../held/items.json", "/img/../../held/items.json", "/./items.json",
		"/img/../items.json", "/img/./" + shown + ".jpg", "//items.json", "//held/items.json", "/img//" + shown + ".jpg",
		"/%2e%2e/rejected.json", "/img/%2e%2e/rejected.json", "/img/..%2frejected.json", "/img/..%2f..%2fheld%2fitems.json",
		"/held%2fitems.json", "/img%2f" + shown + ".jpg", "/%69tems.json", "/%2e/items.json",
		"/img/%252e%252e/rejected.json", "/img/..%252frejected.json", "/held%252fitems.json",
		// backslashes, null bytes and other separators
		`/img\..\rejected.json`, `/img/..\rejected.json`, "/img/..%5crejected.json", "/img%5c" + shown + ".jpg",
		"/items.json%00", "/rejected.json%00.jpg", "/img/" + shown + ".jpg%00", "/img/" + shown + "%00.jpg",
		"/items.json;x", "/items.json#x", "/img/..;/rejected.json", "/items.json%20", "/%c0%ae%c0%ae/rejected.json",
		"http://test/held/items.json", "http://test/../rejected.json",
	} {
		t.Run(path, func(t *testing.T) {
			res, body := raw(t, srv, "GET "+path)
			want(t, res, 404, "no-store")
			if body != "not found\n" {
				t.Errorf("body %q", body)
			}
		})
	}
}

// Go turns these away itself, before our code sees them.
func TestBrokenRequestLinesAreRefused(t *testing.T) {
	srv := start(t, standIn(t))
	for _, line := range []string{"GET /items.json\x00", "GET /rejected.json\x00.jpg", "GET /%", "GET /%zz", "GET ../rejected.json", "GET rejected.json"} {
		res, body := raw(t, srv, line)
		if res.StatusCode != 400 || strings.Contains(body, secret) {
			t.Errorf("%q: %d %q", line, res.StatusCode, body)
		}
	}
}

func TestSymlinksAreNotFollowed(t *testing.T) {
	dir := standIn(t)
	link := func(to, from string) {
		if err := os.Symlink(to, from); err != nil {
			t.Fatal(err)
		}
	}
	link("../held/img/"+held+".jpg", dir+"/img/aaaaaaaaaa.jpg")    // inside the folder
	link("../../held/img/"+held+".jpg", dir+"/img/bbbbbbbbbb.jpg") // outside it
	link(dir+"/rejected.json", dir+"/img/cccccccccc.jpg")          // absolute
	link("gone", dir+"/img/dddddddddd.jpg")
	os.Remove(dir + "/items.json")
	link("held/items.json", dir+"/items.json")
	srv := start(t, dir)
	paths := []string{"/items.json", "/img/aaaaaaaaaa.jpg", "/img/bbbbbbbbbb.jpg", "/img/cccccccccc.jpg", "/img/dddddddddd.jpg"}
	for _, path := range paths {
		res, _ := do(t, "GET", srv.URL+path)
		want(t, res, 404, "no-store")
	}

	os.Rename(dir+"/img", dir+"/old")
	link("held/img", dir+"/img")
	res, _ := do(t, "GET", srv.URL+"/img/"+held+".jpg")
	want(t, res, 404, "no-store")
}

func TestFoldersAreNotFiles(t *testing.T) {
	dir := t.TempDir()
	write(t, dir+"/items.json/x", secret)
	write(t, dir+"/img/"+shown+".jpg/x", secret)
	srv := start(t, dir)
	for _, path := range []string{"/items.json", "/img/" + shown + ".jpg"} {
		res, _ := do(t, "GET", srv.URL+path)
		want(t, res, 404, "no-store")
	}
}

func TestOtherMethodsAreRefused(t *testing.T) {
	srv := start(t, standIn(t))
	for _, line := range []string{"POST /", "PUT /items.json", "DELETE /items.json", "PATCH /", "OPTIONS /", "OPTIONS *", "TRACE /",
		"CONNECT test:80", "get /", "PROPFIND /img/", "POST /held/items.json"} {
		t.Run(line, func(t *testing.T) {
			res, _ := raw(t, srv, line)
			want(t, res, 405, "no-store")
			if got := res.Header.Get("Allow"); got != "GET, HEAD" {
				t.Errorf("Allow %q", got)
			}
		})
	}
}

func TestUnchangedFilesAnswer304(t *testing.T) {
	dir := standIn(t)
	srv := start(t, dir)
	for _, path := range []string{"/", "/items.json", "/robots.txt"} {
		res, _ := do(t, "GET", srv.URL+path)
		tag := res.Header.Get("ETag")
		if tag == "" {
			t.Fatalf("%s has no ETag", path)
		}
		res, body := do(t, "GET", srv.URL+path, "If-None-Match", tag)
		want(t, res, 304, "no-cache")
		if body != "" {
			t.Errorf("%s: 304 with a body", path)
		}
		if path == "/items.json" {
			// Same length, same time: only the text tells them apart.
			info, _ := os.Stat(dir + path)
			write(t, dir+path, `[{"id":"9876543210"}]`)
			os.Chtimes(dir+path, info.ModTime(), info.ModTime())
			res, body = do(t, "GET", srv.URL+path, "If-None-Match", tag)
			want(t, res, 200, "no-cache")
			if !strings.Contains(body, "9876543210") {
				t.Errorf("old list: %q", body)
			}
		}
	}

	photo := srv.URL + "/img/" + shown + ".jpg"
	res, _ := do(t, "GET", photo)
	res, _ = do(t, "GET", photo, "If-Modified-Since", res.Header.Get("Last-Modified"))
	want(t, res, 304, "public, max-age=86400")
}

func TestPartOfAPhoto(t *testing.T) {
	photo := start(t, standIn(t)).URL + "/img/" + shown + ".jpg"
	res, body := do(t, "GET", photo, "Range", "bytes=0-4")
	if res.StatusCode != 206 || body != "small" {
		t.Errorf("%d %q", res.StatusCode, body)
	}
	res, _ = do(t, "GET", photo, "Range", "bytes=999-")
	if res.StatusCode != 416 || strings.Contains(res.Header.Get("Cache-Control"), "max-age") {
		t.Errorf("%d, Cache-Control %q", res.StatusCode, res.Header.Get("Cache-Control"))
	}
}

func TestStoriesArriveWithoutARestart(t *testing.T) {
	dir := filepath.Join(t.TempDir(), "stories")
	srv := start(t, dir)
	check := func(when string, status int) {
		t.Run(when, func(t *testing.T) {
			if res, body := do(t, "GET", srv.URL+"/"); res.StatusCode != 200 || body != pageText {
				t.Errorf("page: %d", res.StatusCode)
			}
			for _, path := range []string{"/items.json", "/img/" + shown + ".jpg"} {
				if res, _ := do(t, "GET", srv.URL+path); res.StatusCode != status {
					t.Errorf("%s: %d, want %d", path, res.StatusCode, status)
				} else if status == 404 {
					want(t, res, 404, "no-store")
				}
			}
		})
	}
	check("missing folder", 404)
	os.Mkdir(dir, 0o755)
	check("empty folder", 404)
	write(t, dir+"/img/"+shown+".jpg", "photo")
	write(t, dir+"/items.json", "[]")
	check("stories added", 200)
	os.RemoveAll(dir)
	check("stories taken away", 404)
}

// A stand-in for storage that misbehaves in ways a real folder won't on demand.
type badFile struct {
	size  int64
	at    int64
	stuck chan struct{}
	err   error // returned once size bytes are read
}

func (f *badFile) Read(p []byte) (int, error) {
	if f.stuck != nil {
		<-f.stuck
	}
	if f.at >= f.size {
		return 0, f.err
	}
	n := min(int64(len(p)), f.size-f.at)
	f.at += n
	return int(n), nil
}

func (f *badFile) Seek(offset int64, whence int) (int64, error) {
	if whence == io.SeekEnd {
		return 1 << 20, nil // says it is longer than what can be read
	}
	f.at = offset
	return offset, nil
}

func (f *badFile) Close() error { return nil }

func failing(open func(string) (io.ReadSeekCloser, time.Time, error)) *site {
	s := newSite([]byte(pageText), "")
	s.open, s.wait = open, 100*time.Millisecond
	return s
}

func TestFailingStorageIsAServerError(t *testing.T) {
	stuck := make(chan struct{})
	defer close(stuck)
	broken := errors.New("input/output error")
	notAFolder := filepath.Join(t.TempDir(), "file")
	write(t, notAFolder, "")
	for name, s := range map[string]*site{
		"folder can't be opened": newSite([]byte(pageText), notAFolder),
		"file can't be opened":   failing(func(string) (io.ReadSeekCloser, time.Time, error) { return nil, time.Time{}, broken }),
		"file can't be read":     failing(func(string) (io.ReadSeekCloser, time.Time, error) { return &badFile{err: broken}, time.Time{}, nil }),
		"slow to open":           failing(func(string) (io.ReadSeekCloser, time.Time, error) { <-stuck; return nil, time.Time{}, broken }),
		"slow to read":           failing(func(string) (io.ReadSeekCloser, time.Time, error) { return &badFile{stuck: stuck}, time.Time{}, nil }),
		"crash":                  failing(func(string) (io.ReadSeekCloser, time.Time, error) { panic("oops") }),
	} {
		t.Run(name, func(t *testing.T) {
			srv := serve(t, s)
			for _, path := range []string{"/items.json", "/img/" + shown + ".jpg"} {
				res, _ := do(t, "GET", srv.URL+path)
				want(t, res, 503, "no-store")
			}
			res, _ := do(t, "GET", srv.URL+"/")
			want(t, res, 200, "no-cache")
		})
	}
}

// Every stuck read holds a thread, and Go stops the program at 10,000 of them.
func TestStuckReadsDoNotPileUp(t *testing.T) {
	stuck := make(chan struct{})
	defer close(stuck)
	var mu sync.Mutex
	running := 0
	s := failing(func(string) (io.ReadSeekCloser, time.Time, error) {
		mu.Lock()
		running++
		mu.Unlock()
		<-stuck
		return nil, time.Time{}, os.ErrNotExist
	})
	srv := serve(t, s)
	var wg sync.WaitGroup
	for range 3 * maxReads {
		wg.Go(func() {
			res, err := http.Get(srv.URL + "/items.json")
			if err != nil {
				t.Error(err)
				return
			}
			res.Body.Close()
			if res.StatusCode != 503 {
				t.Errorf("status %d", res.StatusCode)
			}
		})
	}
	wg.Wait()
	mu.Lock()
	defer mu.Unlock()
	if running > maxReads {
		t.Errorf("%d reads at once, want at most %d", running, maxReads)
	}
}

func TestPhotoCutShortIsNotTakenAsWhole(t *testing.T) {
	srv := serve(t, failing(func(string) (io.ReadSeekCloser, time.Time, error) {
		return &badFile{size: 1000, err: errors.New("input/output error")}, time.Time{}, nil
	}))
	res, err := http.Get(srv.URL + "/img/" + shown + ".jpg")
	if err != nil {
		t.Fatal(err)
	}
	defer res.Body.Close()
	if _, err := io.ReadAll(res.Body); err == nil {
		t.Error("the browser would keep half a photo for a day")
	}
}

func TestManyPhotosAtOnceStayOutOfMemory(t *testing.T) {
	dir := t.TempDir()
	const size, visitors = 64 << 20, 40
	write(t, dir+"/img/"+shown+".jpg", "")
	if err := os.Truncate(dir+"/img/"+shown+".jpg", size); err != nil {
		t.Fatal(err)
	}
	srv := start(t, dir)
	for range visitors { // all are part way through at the same time
		res, err := http.Get(srv.URL + "/img/" + shown + ".jpg")
		if err != nil {
			t.Fatal(err)
		}
		defer res.Body.Close()
		if _, err := io.ReadFull(res.Body, make([]byte, 1000)); err != nil || res.ContentLength != size {
			t.Fatal(err, res.ContentLength)
		}
	}
	runtime.GC()
	var m runtime.MemStats
	runtime.ReadMemStats(&m)
	if m.HeapAlloc > size/2 {
		t.Errorf("%d MB in use for %d visitors", m.HeapAlloc>>20, visitors)
	}
}

func TestLogsLeaveVisitorsOut(t *testing.T) {
	var mu sync.Mutex
	var out bytes.Buffer
	log.SetOutput(writerFunc(func(p []byte) (int, error) { mu.Lock(); defer mu.Unlock(); return out.Write(p) }))
	defer log.SetOutput(io.Discard)
	for _, s := range []*site{
		newSite([]byte(pageText), standIn(t)),
		failing(func(string) (io.ReadSeekCloser, time.Time, error) { return nil, time.Time{}, errors.New("broken") }),
		failing(func(string) (io.ReadSeekCloser, time.Time, error) { panic("oops") }),
	} {
		srv := serve(t, s)
		for _, path := range []string{"/", "/items.json", "/nope", "/img/" + shown + ".jpg"} {
			do(t, "GET", srv.URL+path, "X-Forwarded-For", "203.0.113.9", "User-Agent", "visitor-browser")
		}
		raw(t, srv, "GET /%zz")
	}
	mu.Lock()
	defer mu.Unlock()
	got := out.String()
	for _, private := range []string{"127.0.0.1", "203.0.113.9", "visitor-browser"} {
		if strings.Contains(got, private) {
			t.Errorf("log has %q:\n%s", private, got)
		}
	}
	for _, needed := range []string{"items.json: broken", "oops"} {
		if !strings.Contains(got, needed) {
			t.Errorf("log lacks %q:\n%s", needed, got)
		}
	}
}

// Go's own log names the visitor when an answer crashes part way.
func TestCrashPartWayLeavesVisitorsOut(t *testing.T) {
	logged := make(chan string, 10)
	log.SetOutput(writerFunc(func(p []byte) (int, error) { logged <- string(p); return len(p), nil }))
	defer log.SetOutput(io.Discard)
	srv := serve(t, failing(func(string) (io.ReadSeekCloser, time.Time, error) {
		return &crashingFile{Reader: strings.NewReader("photo")}, time.Time{}, nil
	}))
	if res, err := http.Get(srv.URL + "/img/" + shown + ".jpg"); err == nil {
		if _, err := io.ReadAll(res.Body); err == nil {
			t.Error("the browser would keep half a photo for a day")
		}
		res.Body.Close()
	}
	srv.Close() // waits for the connection to end, and so for its log line
	select {
	case line := <-logged:
		t.Errorf("logged %q", line)
	case <-time.After(100 * time.Millisecond):
	}
}

// crashingFile can be opened and checked, then crashes while it is being sent.
type crashingFile struct {
	*strings.Reader
	reads int
}

func (f *crashingFile) Read(p []byte) (int, error) {
	if f.reads++; f.reads > 1 {
		panic("oops")
	}
	return f.Reader.Read(p)
}

func (f *crashingFile) Close() error { return nil }

type writerFunc func([]byte) (int, error)

func (f writerFunc) Write(p []byte) (int, error) { return f(p) }

func TestSettingsAndCleanStop(t *testing.T) {
	dir := standIn(t)
	const size = 32 << 20 // more than the connection holds by itself
	if err := os.Truncate(dir+"/img/"+shown+"-big.jpg", size); err != nil {
		t.Fatal(err)
	}
	page := filepath.Join(t.TempDir(), "page.html")
	write(t, page, pageText)
	l, err := net.Listen("tcp", "127.0.0.1:0")
	if err != nil {
		t.Fatal(err)
	}
	_, port, _ := net.SplitHostPort(l.Addr().String())
	l.Close()

	var out bytes.Buffer
	cmd := exec.Command(os.Args[0])
	cmd.Env = append(os.Environ(), "RUN_SERVER=1", "PORT="+port, "STORIES_DIR="+dir, "PAGE_FILE="+page)
	cmd.Stdout, cmd.Stderr = &out, &out
	if err := cmd.Start(); err != nil {
		t.Fatal(err)
	}
	defer cmd.Process.Kill()
	url := "http://127.0.0.1:" + port
	for i := 0; ; i++ {
		if res, err := http.Get(url + "/items.json"); err == nil {
			res.Body.Close()
			if res.StatusCode != 200 {
				t.Fatalf("items.json: %d", res.StatusCode)
			}
			break
		} else if i > 100 {
			t.Fatal(err)
		}
		time.Sleep(50 * time.Millisecond)
	}

	res, err := http.Get(url + "/img/" + shown + "-big.jpg")
	if err != nil {
		t.Fatal(err)
	}
	defer res.Body.Close()
	cmd.Process.Signal(syscall.SIGTERM)
	time.Sleep(300 * time.Millisecond)
	if n, err := io.Copy(io.Discard, res.Body); err != nil || n != size {
		t.Errorf("a photo on its way was cut off at %d: %v", n, err)
	}
	if err := cmd.Wait(); err != nil {
		t.Errorf("stopped with %v:\n%s", err, out.String())
	}
}

func TestDefaults(t *testing.T) {
	t.Setenv("PORT", "")
	t.Setenv("STORIES_DIR", "")
	if got := setting("PORT", "8080"); got != "8080" {
		t.Errorf("PORT %q", got)
	}
	if defaultPort != "8080" || defaultStories != "/stories" {
		t.Errorf("defaults %q %q", defaultPort, defaultStories)
	}
}

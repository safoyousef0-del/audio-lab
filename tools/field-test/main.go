package main

import (
	"bytes"
	"crypto/sha256"
	_ "embed"
	"encoding/base64"
	"flag"
	"fmt"
	"io"
	"net"
	"net/http"
	"os"
	"os/exec"
	"regexp"
	"runtime"
	"strings"
	"time"
)

const localURL = "http://127.0.0.1:8765/"

// These pages are populated at build time from the frozen candidate and the testing guide.
//
//go:embed audio_lab.html
var application []byte

//go:embed guide.html
var guide []byte

var proxyHost = regexp.MustCompile("^[a-z0-9-]+\\.[a-z0-9-]+\\.ts\\.net:8443$")

func allowedHost(r *http.Request) bool {
	if r.Header.Get("Tailscale-Funnel-Request") != "" {
		return false
	}
	host := strings.ToLower(r.Host)
	if host == "127.0.0.1:8765" || host == "localhost:8765" {
		return true
	}
	return proxyHost.MatchString(host) && r.Header.Get("X-Forwarded-Proto") == "https" &&
		r.Header.Get("Tailscale-User-Login") != ""
}

func inlineHashes(page []byte, tag string) string {
	re := regexp.MustCompile("(?s)<" + tag + "\\b[^>]*>(.*?)</" + tag + ">")
	var hashes []string
	for _, block := range re.FindAllSubmatch(page, -1) {
		sum := sha256.Sum256(block[1])
		hashes = append(hashes, "'sha256-"+base64.StdEncoding.EncodeToString(sum[:])+"'")
	}
	if len(hashes) == 0 {
		return "'none'"
	}
	return strings.Join(hashes, " ")
}

type page struct {
	content []byte
	policy  string
}

func prepare(content []byte) page {
	// HTML parsers normalize newline sequences before evaluating CSP.
	normalized := bytes.ReplaceAll(content, []byte("\r\n"), []byte("\n"))
	normalized = bytes.ReplaceAll(normalized, []byte("\r"), []byte("\n"))
	policy := fmt.Sprintf("default-src 'none'; script-src %s; style-src %s; base-uri 'none'; form-action 'none'; frame-ancestors 'none'",
		inlineHashes(normalized, "script"), inlineHashes(normalized, "style"))
	return page{content, policy}
}

func handler() http.Handler {
	pages := map[string]page{"/": prepare(guide), "/audio_lab.html": prepare(application)}
	return http.HandlerFunc(func(w http.ResponseWriter, r *http.Request) {
		if !allowedHost(r) {
			http.Error(w, "Unrecognized host", http.StatusMisdirectedRequest)
			return
		}
		if r.Method != http.MethodGet && r.Method != http.MethodHead {
			w.Header().Set("Allow", "GET, HEAD")
			http.Error(w, "Method not allowed", http.StatusMethodNotAllowed)
			return
		}
		p, ok := pages[r.URL.EscapedPath()]
		if !ok {
			http.NotFound(w, r)
			return
		}
		w.Header().Set("Content-Type", "text/html; charset=utf-8")
		w.Header().Set("Content-Security-Policy", p.policy)
		w.Header().Set("Permissions-Policy", "microphone=(self), camera=(), geolocation=()")
		w.Header().Set("Referrer-Policy", "no-referrer")
		w.Header().Set("X-Content-Type-Options", "nosniff")
		w.Header().Set("Cache-Control", "no-store")
		w.Header().Set("X-Robots-Tag", "noindex, nofollow")
		http.ServeContent(w, r, "page.html", time.Time{}, bytes.NewReader(p.content))
	})
}

func applicationOpen() bool {
	client := &http.Client{Timeout: time.Second, CheckRedirect: func(*http.Request, []*http.Request) error {
		return http.ErrUseLastResponse
	}}
	resp, err := client.Get(localURL + "audio_lab.html")
	if err != nil {
		return false
	}
	defer resp.Body.Close()
	content, err := io.ReadAll(io.LimitReader(resp.Body, int64(len(application))+1))
	return err == nil && resp.StatusCode == http.StatusOK && bytes.Equal(content, application)
}

func openBrowser() {
	if runtime.GOOS == "windows" {
		// Use the Windows URL handler for a constant loopback URL.
		if err := exec.Command("rundll32.exe", "url.dll,FileProtocolHandler", localURL).Run(); err != nil {
			fmt.Println("Open this address in Edge or Chrome:", localURL)
		}
	}
}

func main() {
	noBrowser := flag.Bool("no-browser", false, "Do not open the browser")
	flag.Parse()

	listener, err := net.Listen("tcp4", "127.0.0.1:8765")
	if err != nil {
		if !applicationOpen() {
			fmt.Fprintln(os.Stderr, "Cannot start Audio Lab. Port 8765 may be busy:", err)
			os.Exit(1)
		}
		fmt.Println("Audio Lab is already running:", localURL)
		if !*noBrowser {
			openBrowser()
		}
		return
	}
	fmt.Println("Audio Lab V6 field test (b732a75)")
	fmt.Println("Open this address:", localURL)
	fmt.Println("Keep this window open. To stop Audio Lab, close it or press Ctrl+C.")
	if !*noBrowser {
		go openBrowser()
	}
	server := http.Server{
		Handler: handler(), ReadHeaderTimeout: 5 * time.Second, ReadTimeout: 10 * time.Second,
		WriteTimeout: 15 * time.Second, IdleTimeout: 30 * time.Second, MaxHeaderBytes: 16 * 1024,
	}
	if err := server.Serve(listener); err != nil {
		fmt.Fprintln(os.Stderr, "Audio Lab stopped:", err)
		os.Exit(1)
	}
}

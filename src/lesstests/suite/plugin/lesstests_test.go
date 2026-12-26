package example

import (
	"bytes"
	"encoding/base64"
	"encoding/json"
	"io"
	"net/http"
	"net/http/httptest"
	"os"
	"strings"
	"sync"
	"testing"
	"time"
)

// This file follows go.mod, so it uses no language feature newer than Go 1.9.

// lessTests marks one leaf test after any call to t.Parallel.
func lessTests(t *testing.T) func() {
	t.Helper()
	if file := os.Getenv("LESSTESTS_GO_PICK"); file != "" {
		// Go may run an extra sibling when its name contains a slash.
		data, err := os.ReadFile(file)
		if err != nil {
			t.Fatal(err)
		}
		if !strings.Contains(string(data), "\n"+t.Name()+"\n") {
			t.Skip("Outside the lesstests pick")
		}
		seen, err := os.OpenFile(file+".seen", os.O_APPEND|os.O_WRONLY|os.O_CREATE, 0600)
		if err != nil {
			t.Fatal(err)
		}
		defer seen.Close()
		if _, err := seen.WriteString(t.Name() + "\n"); err != nil {
			t.Fatal(err)
		}
		return func() {}
	}
	if file := os.Getenv("LESSTESTS_GO_RECORD"); file != "" {
		lessTestsAppend(t, file, map[string]interface{}{"start": "go#" + t.Name()})
		return func() {}
	}
	port := os.Getenv("LESSTESTS_CONTROL_PORT")
	if port == "" {
		return func() {}
	}
	client := http.Client{Timeout: 5 * time.Second}
	mark := func(event string) {
		t.Helper()
		url := "http://127.0.0.1:" + port + "/" + event
		r, err := client.Post(url, "text/plain", strings.NewReader("go#"+t.Name()))
		if err != nil {
			t.Fatal(err)
		}
		defer r.Body.Close()
		if r.StatusCode != http.StatusNoContent {
			t.Fatalf("lesstests %s returned %s", event, r.Status)
		}
	}
	mark("start")
	t.Cleanup(func() {
		switch {
		case t.Failed():
			mark("failed")
		case t.Skipped():
			mark("skipped")
		default:
			mark("passed")
		}
	})
	// Go runs cleanup before it sets Failed for a panic in the test body.
	return func() {
		if value := recover(); value != nil {
			t.Fail()
			panic(value)
		}
	}
}

var lessTestsLock sync.Mutex

func lessTestsAppend(t testing.TB, path string, row map[string]interface{}) {
	t.Helper()
	lessTestsLock.Lock()
	defer lessTestsLock.Unlock()
	file, err := os.OpenFile(path, os.O_APPEND|os.O_WRONLY|os.O_CREATE, 0600)
	if err != nil {
		t.Fatal(err)
	}
	err = json.NewEncoder(file).Encode(row)
	closeErr := file.Close()
	if err != nil {
		t.Fatal(err)
	}
	if closeErr != nil {
		t.Fatal(closeErr)
	}
}

// lessTestsServeHTTP sends one request to the original handler and recorder.
func lessTestsServeHTTP(t testing.TB, handler http.Handler, w *httptest.ResponseRecorder, r *http.Request) {
	t.Helper()
	path := os.Getenv("LESSTESTS_GO_RECORD")
	if path == "" {
		handler.ServeHTTP(w, r)
		return
	}
	if w.Body == nil || w.Body.Len() != 0 {
		t.Fatal("lesstests needs a fresh httptest.NewRecorder for each call")
	}
	method, target := r.Method, r.URL.RequestURI()
	var body []byte
	if r.Body != nil && r.Body != http.NoBody {
		var err error
		body, err = io.ReadAll(r.Body)
		if err != nil {
			t.Fatal(err)
		}
		r.Body = struct {
			io.Reader
			io.Closer
		}{bytes.NewReader(body), r.Body}
	}
	row := map[string]interface{}{
		"test": "go#" + t.Name(), "method": method, "target": target,
		"request_body": base64.StdEncoding.EncodeToString(body),
	}
	// Leave a panic untouched so the caller can still recover it.
	defer func() {
		if _, ok := row["status"]; !ok {
			row["error"] = "ServeHTTP did not return"
		}
		lessTestsAppend(t, path, row)
	}()
	handler.ServeHTTP(w, r)
	row["status"] = w.Code
	row["answer_body"] = base64.StdEncoding.EncodeToString(w.Body.Bytes())
}

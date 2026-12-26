package example

import (
	"net/http"
	"os"
	"strings"
	"testing"
	"time"
)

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

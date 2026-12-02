// Intentionally vulnerable Go service used by Aegis tests. Do not deploy.
package main

import (
	"crypto/md5"
	"database/sql"
	"net/http"
	"os/exec"
)

var db *sql.DB

func runHandler(w http.ResponseWriter, r *http.Request) {
	exec.Command("sh", "-c", r.URL.Query().Get("cmd")).Run()
}

func listHandler(w http.ResponseWriter, r *http.Request) {
	db.Query("SELECT * FROM t WHERE x = '" + r.URL.Query().Get("x") + "'")
	md5.Sum([]byte("x"))
}

func AuthMiddleware(next http.Handler) http.Handler { return next }

func main() {
	http.HandleFunc("/run", runHandler)
	http.Handle("/list", AuthMiddleware(http.HandlerFunc(listHandler)))
	http.ListenAndServe(":8080", nil)
}

//go:build ignore

// Go build overlay for a serial test run. The parser skips strings and comments.
package main

import (
	"bytes"
	"encoding/json"
	"fmt"
	"go/ast"
	"go/parser"
	"go/token"
	"log"
	"os"
	"regexp"
)

func check(err error) {
	if err != nil {
		log.Fatal(err)
	}
}

func main() {
	overlay := os.Args[1]
	parallel := regexp.MustCompile(`^[\pL_][\pL\p{Nd}_]*\.Parallel\(\)$`)
	files := map[string]string{}
	for i, path := range os.Args[2:] {
		data, err := os.ReadFile(path)
		check(err)
		set := token.NewFileSet()
		file, err := parser.ParseFile(set, path, data, parser.SkipObjectResolution)
		check(err)
		lines := bytes.Split(data, []byte("\n"))
		count := 0
		ast.Inspect(file, func(n ast.Node) bool {
			if stmt, ok := n.(*ast.ExprStmt); ok {
				line := set.PositionFor(stmt.Pos(), false).Line - 1
				if parallel.Match(bytes.TrimSpace(lines[line])) {
					lines[line] = nil
					count++
				}
			}
			return true
		})
		if count > 0 {
			files[path] = fmt.Sprintf("%s.%d.go", overlay, i)
			check(os.WriteFile(files[path], bytes.Join(lines, []byte("\n")), 0600))
			fmt.Printf("Omitted %d Parallel calls in %s\n", count, path)
		}
	}
	if len(files) == 0 {
		fmt.Println("Omitted 0 Parallel calls")
	}
	data, err := json.Marshal(map[string]interface{}{"Replace": files})
	check(err)
	check(os.WriteFile(overlay, data, 0600))
}

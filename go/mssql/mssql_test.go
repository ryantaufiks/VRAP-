package mssql

import "testing"

func TestQuote(t *testing.T) {
	for in, want := range map[string]string{"orders": "[orders]", "dbo.a]; DROP TABLE x--": "[dbo].[a]]; DROP TABLE x--]"} {
		if got := Quote(in); got != want {
			t.Errorf("%q: %q", in, got)
		}
	}
	if got := Literal("a'; DROP DATABASE x--"); got != "N'a''; DROP DATABASE x--'" {
		t.Error(got)
	}
}

package main

import (
	"context"
	"errors"
	"testing"
	"time"

	"github.com/jackc/pgx/v5"
)

type outboxAgeRow struct {
	seconds float64
	err     error
}

func (row outboxAgeRow) Scan(dest ...any) error {
	*dest[0].(*float64) = row.seconds
	return row.err
}

func TestCheckOutbox(t *testing.T) {
	missing := errors.New("company_outbox does not exist")
	for _, tt := range []struct {
		name    string
		row     outboxAgeRow
		wantErr bool
	}{
		{name: "empty"},
		{name: "at limit", row: outboxAgeRow{seconds: 60}},
		{name: "stalled", row: outboxAgeRow{seconds: 60.5}, wantErr: true},
		{name: "missing schema", row: outboxAgeRow{err: missing}, wantErr: true},
	} {
		t.Run(tt.name, func(t *testing.T) {
			query := func(context.Context, string, ...any) pgx.Row { return tt.row }
			err := checkOutbox(context.Background(), query, time.Minute)
			if (err != nil) != tt.wantErr {
				t.Fatalf("checkOutbox() = %v, want error %v", err, tt.wantErr)
			}
			if tt.row.err != nil && !errors.Is(err, tt.row.err) {
				t.Fatalf("checkOutbox() did not preserve %v: %v", tt.row.err, err)
			}
		})
	}
}

func TestOutboxMaxAge(t *testing.T) {
	if got, err := outboxMaxAge(""); got != time.Minute || err != nil {
		t.Fatalf("default = %v, %v", got, err)
	}
	if got, err := outboxMaxAge("15"); got != 15*time.Second || err != nil {
		t.Fatalf("configured = %v, %v", got, err)
	}
	for _, input := range []string{"-1", "0", "NaN", "4294967296"} {
		if _, err := outboxMaxAge(input); err == nil {
			t.Errorf("accepted %q", input)
		}
	}
}

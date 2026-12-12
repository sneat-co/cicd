package coveragefixture

import (
	"testing"

	"example.org/coveragefixture/internal/amount"
)

// The only exercise of amount.Sum is in a different package.
func TestSum(t *testing.T) {
	if got := amount.Sum(1, 2); got != 3 {
		t.Fatalf("sum = %d, want 3", got)
	}
}

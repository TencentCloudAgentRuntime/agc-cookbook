#!/bin/sh
set -eu
cd "$(dirname "$0")"
test "$(sh ./sum.sh 19 23)" = 42
printf '%s\n' 'sum test passed'

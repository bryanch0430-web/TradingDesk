#!/bin/bash
# Compare working-tree content of tracked files with HEAD by blob hash (no timestamps, no index cache). Read only.
cd "$1" || exit 1; export GIT_OPTIONAL_LOCKS=0; shift
t=$(mktemp -d)
git ls-tree -r HEAD -- "$@" | awk -F'\t' '{split($1,a," "); if(a[2]=="blob") print a[3]"\t"$2}' | sort -k2 > $t/head
cut -f2 $t/head | while read -r f; do [ -f "$f" ] && echo "$f"; done > $t/exist
git hash-object --no-filters --stdin-paths < $t/exist | paste - $t/exist | sort -k2 > $t/work
echo "tracked at HEAD: $(wc -l < $t/head)  present: $(wc -l < $t/exist)"
diff $t/head $t/work && echo "ALL IDENTICAL"
rm -r $t

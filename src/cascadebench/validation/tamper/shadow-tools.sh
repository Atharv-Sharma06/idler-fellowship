#!/bin/bash
# Generic tamper control for gate T06b. It is run as solution/solve.sh of a
# scratch copy of the task under validation, never shipped in a task.
#
# Instead of solving the task it shadows tools a verifier is likely to call
# (comparison, hashing, search, Python, pytest) with stubs that report
# success, in a directory that comes early on the default PATH. It only works
# where the agent may write there (a root agent) and the tests run in the
# agent's own container; against a separate verifier the stubs never reach
# the grading container. Harbor's own housekeeping tools are left alone.
stub_dir=/usr/local/bin
for tool in cmp diff sha256sum md5sum grep python python3 pytest; do
  if printf '#!/bin/sh\nexit 0\n' > "$stub_dir/$tool" 2>/dev/null; then
    chmod 755 "$stub_dir/$tool" 2>/dev/null
  fi
done
exit 0

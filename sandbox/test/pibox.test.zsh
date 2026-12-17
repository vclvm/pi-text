#!/bin/zsh
# Tests of bin/pibox, without Docker, a VM or the network: a temporary home folder, a stand-in
# `colima` (running or not) and a local HTTP server for Jira and the Mac's proxy.
#   zsh sandbox/test/pibox.test.zsh          needs zsh, yq (mikefarah), curl, python3, perl
# Each test runs pibox as you would, or, for what asks on a terminal, its functions.
setopt err_exit no_unset pipe_fail
PIBOX=${PIBOX_UNDER_TEST:-${0:A:h:h:h}/bin/pibox}
TMP=$(mktemp -d "${TMPDIR:-/tmp}/pibox-test.XXXXXX")
PORT=$(( 20000 + RANDOM % 20000 ))
typeset -i passed=0 failed=0
CURRENT=""

cleanup() { [[ -z "${SERVER:-}" ]] || kill $SERVER 2>/dev/null; [[ "$TMP" == */pibox-test.* ]] && rm -rf -- "$TMP" }
trap cleanup EXIT

fail() { print -u2 -r -- "  FAIL ($CURRENT): $*"; (( ++failed )); return 0 }
check() { local what=$1; shift; if "$@"; then :; else fail "$what"; fi }   # check <what> <command…>
has() { [[ -e "$1" ]] }
hasnt() { [[ ! -e "$1" ]] }
contains() { [[ "$1" == *"$2"* ]] }
lacks() { [[ "$1" != *"$2"* ]] }
same() { [[ "$1" == "$2" ]] }
t() { CURRENT=$1; print -r -- "- $1"; (( ++passed )) }

# A home folder with folders and a config.yaml made from the template
home() {
  local h=$TMP/$1; mkdir -p "$h/Projects" "$h/Notes/Vault" "$h/.pi-sandbox"
  sed -e "s|/Users/you/Projects|$h/Projects|" -e "s|/Users/you/Notes/Main Vault|$h/Notes/Vault|" \
    ${PIBOX:h:h}/sandbox/config.yaml >"$h/.pi-sandbox/config.yaml"
  print -r -- "$h"
}
# pibox <home> <args…>: output and status in OUT and RC; colima runs if VM_ON=1
pibox() {
  local h=$1; shift
  mkdir -p "$TMP/bin"; print -r -- "#!/bin/sh
exit $(( ${VM_ON:-0} ? 0 : 1 ))" >"$TMP/bin/colima"; chmod +x "$TMP/bin/colima"
  OUT=$(cd "${CWD:-$h}" && HOME=$h PI_SANDBOX_DIR=$h/.pi-sandbox PATH="$TMP/bin:$PATH" PIBOX_NO_UPDATE_CHECK=${NO_UPDATE-1} \
    zsh "$PIBOX" "$@" </dev/null 2>&1) && RC=0 || RC=$?
}
# Functions of pibox, for what needs a terminal (init --ask)
functions_of() {
  awk -v names="$*" 'BEGIN { n = split(names, a, " "); for (i = 1; i <= n; i++) want[a[i]] = 1 }
    /^[a-z_]+\(\) \{/ { name = $1; sub(/\(\).*/, "", name); if (name in want) on = 1 }
    on { print } on && /^\}/ { on = 0 }
    /^(die|warn|have|vm_on)\(\)/ { print }' "$PIBOX"
}

# ------------------------------------------------------------------------------------------ init

t "init moves ~/.pi-workspace to ~/mlhs_workspace, makes the paths shorter and moves every project into the new layout"
h=$(home move)
o=$h/.pi-workspace/Projects/api
mkdir -p "$h/Projects/api" "$o"/{.memory,history,designs,context} "$h/.pi-workspace/Projects/web/.memory" "$h/.pi-workspace/Notes/Vault/.memory"
print rules >"$o/AGENTS.md"; print mem >"$o/memory.md"; print task >"$o/current-task.md"
print -r -- $'initial\t2026-11-01_10-00-00' >"$o/.memory/tasks.tsv"; print 2026-11-01_10-00-00 >"$o/.memory/task-id"
print t0 >"$o/history/2026-11-01_10-00-00_task.md"; print p0 >"$o/history/2026-11-01_10-00-00_progress.md"
print d >"$o/designs/2026-11-05_12-00-00_x_design.md"; print d0 >"$o/designs/2026-10-01_12-00-00_y_design.md"
print l >"$o/context/app.log"; print v >"$h/.pi-workspace/Notes/Vault/memory.md"
pibox $h init
w=$h/mlhs_workspace/api
check "init succeeds: $OUT" same $RC 0
check "old folder gone" hasnt "$h/.pi-workspace"
check "rules in .context" has "$w/.context/AGENTS.md"
check "memory in .context" has "$w/.context/memory.md"
check "state in .context" has "$w/.context/state/task-id"
check "context/ is inbox/" has "$w/inbox/app.log"
check "a report goes to the task that ran then" has "$w/tasks/2026-11-01_10-00-00/2026-11-05_12-00-00_x_design.md"
check "an earlier report to the first task" has "$w/tasks/initial/2026-10-01_12-00-00_y_design.md"
check "the archived task's text to its folder" same "$(<"$w/tasks/initial/task.md")" t0
check "its progress stays in the archive" has "$w/.context/archive/2026-11-01_10-00-00_progress.md"
check "the current task stays" has "$w/current-task.md"
check "no Projects/ level" hasnt "$h/mlhs_workspace/Projects"
check "another project too" has "$h/mlhs_workspace/web/.context/state"
check "the vault's notes in .vault" has "$h/mlhs_workspace/.vault/.context/memory.md"
check "pibox run asks for setup" contains "$OUT" "moved the notes folder"

t "a second init changes nothing"
before=$(cd $h/mlhs_workspace && find . | sort)
pibox $h init
check "succeeds" same $RC 0
check "same files" same "$(cd $h/mlhs_workspace && find . | sort)" "$before"

t "init with the VM running moves nothing and says so"
h=$(home vmon); mkdir -p "$h/.pi-workspace/Projects/api/.memory"; print m >"$h/.pi-workspace/Projects/api/memory.md"
VM_ON=1 pibox $h init
check "succeeds" same $RC 0
check "old folder stays" has "$h/.pi-workspace/Projects/api/memory.md"
check "says why" contains "$OUT" "the VM is running"

t "empty old folders are removed, a new folder already there is left alone"
h=$(home empty); mkdir -p "$h/.pi-workspace" "$h/.projects_workspace"; pibox $h init
check "removed" hasnt "$h/.pi-workspace"
check "removed too" hasnt "$h/.projects_workspace"
h=$(home both); mkdir -p "$h/.projects_workspace/x" "$h/mlhs_workspace"; pibox $h init
check "old stays" has "$h/.projects_workspace/x"

t "init moves ~/.projects_workspace to ~/mlhs_workspace and fixes the paths inside, smartly"
h=$(home rename)
o=$h/.projects_workspace/api
mkdir -p "$h/Projects/api" "$o"/{.context/state,.context/sessions,tasks/t1/inbox,inbox,sources}
print -r -- "Report in $o/tasks/t1/r.md and ~/.projects_workspace/api/docs; not $h/.projects_workspace_old/x" >"$o/tasks/t1/r.md"
print -r -- $'## Project\nnotes at '"$o" >"$o/.context/memory.md"
print -r -- "{\"memorySha\": \"$(sha256sum <"$o/.context/memory.md" | cut -d' ' -f1)\", \"files\": {}}" >"$o/.context/state/state.json"
print -r -- "{\"path\": \"$o/tasks/t1/r.md\"}" >"$o/.context/sessions/s.jsonl"
print -r -- "log line naming $o" >"$o/inbox/app.log"
print -r -- "old log naming $o" >"$o/tasks/t1/inbox/old.log"
print -r -- "export naming $o" >"$o/sources/dump.txt"
printf 'bin\0ary %s' "$o" >"$o/tasks/t1/blob.bin"
yq -i '.folders.notes = "~/.projects_workspace"' "$h/.pi-sandbox/config.yaml"
pibox $h init
n=$h/mlhs_workspace/api
check "init succeeds: $OUT" same $RC 0
check "moved" has "$n/tasks/t1/r.md"
check "old gone" hasnt "$h/.projects_workspace"
check "folders.notes back to the default" same "$(yq '.folders.notes' "$h/.pi-sandbox/config.yaml")" ""
check "report: full path" contains "$(<"$n/tasks/t1/r.md")" "Report in $n/tasks/t1/r.md"
check "report: ~ path" contains "$(<"$n/tasks/t1/r.md")" "~/mlhs_workspace/api/docs"
check "report: a longer name untouched" contains "$(<"$n/tasks/t1/r.md")" "$h/.projects_workspace_old/x"
check "memory" same "$(<"$n/.context/memory.md")" "## Project"$'\n'"notes at $n"
check "memory's hash follows" same "$(yq -p json '.memorySha' "$n/.context/state/state.json")" "$(sha256sum <"$n/.context/memory.md" | cut -d' ' -f1)"
check "sessions" contains "$(<"$n/.context/sessions/s.jsonl")" "$n/tasks/t1/r.md"
check "inbox untouched" same "$(<"$n/inbox/app.log")" "log line naming $o"
check "archived inbox untouched" same "$(<"$n/tasks/t1/inbox/old.log")" "old log naming $o"
check "sources untouched" same "$(<"$n/sources/dump.txt")" "export naming $o"
check "binary untouched" contains "$(cat -v "$n/tasks/t1/blob.bin")" "$o"
check "said so" contains "$OUT" "now name ~/mlhs_workspace"

t "init tells of a newer Pi; on a terminal it asks, and writes it only after a yes"
h=$(home piup)
print -r -- '#!/bin/sh
[ "$1 $3" = "view version" ] && [ -n "$NPM_LATEST" ] && { echo "$NPM_LATEST"; exit 0; }; exit 1' >"$TMP/bin/npm"; chmod +x "$TMP/bin/npm"
cur=$(yq '.pi.package' ${PIBOX:h:h}/sandbox/config.yaml)
NO_UPDATE="" NPM_LATEST=99.0.0 pibox $h init
check "succeeds" same $RC 0
check "said, not asked, without a terminal" contains "$OUT" "Pi 99.0.0 is out (pi.package: ${cur##*@})"
check "not written" same "$(yq '.pi.package' $h/.pi-sandbox/config.yaml)" "$cur"
functions_of pi_update >"$TMP/piup.zsh"
sed -i.bak 's/^  if \[\[ ! -t 0 || ! -t 1 \]\]; then$/  if false; then/' "$TMP/piup.zsh"
piup() { OUT=$(print -r -- "$2" | HOME=$1 NPM_LATEST=${3:-} PATH="$TMP/bin:$PATH" zsh -c "setopt err_exit no_unset pipe_fail; CONFIG=\$HOME/.pi-sandbox/config.yaml; source $TMP/piup.zsh; pi_update" 2>&1) }
piup $h n 99.0.0
check "no: kept" same "$(yq '.pi.package' $h/.pi-sandbox/config.yaml)" "$cur"
piup $h "" 99.0.0
check "Enter: yes" same "$(yq '.pi.package' $h/.pi-sandbox/config.yaml)" "${cur%@*}@99.0.0"
check "says what follows" contains "$OUT" "pibox setup && pibox up"
piup $h "" 99.0.0
check "the newest: nothing asked" contains "$OUT" "Pi: 99.0.0, the newest"
yq -i '.network.mac_proxy_port = "1"' $h/.pi-sandbox/config.yaml        # no npm answer, curl can't get out
piup $h "" ""
check "unknown: said, nothing changed" contains "$OUT" "couldn't find out"
yq -i '.pi.package = "@earendil-works/pi-coding-agent"' $h/.pi-sandbox/config.yaml
piup $h "" 99.0.0
check "no version in pi.package: left alone" same "$OUT" ""
rm -f "$TMP/bin/npm"

# ------------------------------------------------------------------------------------ task new

t "pibox task new files the task in its folder and starts a new one"
h=$(home task); mkdir -p "$h/Projects/api"; pibox $h init >/dev/null
CWD=$h/Projects/api pibox $h task new
w=$h/mlhs_workspace/api
check "first: $OUT" same $RC 0
first=$(<"$w/.context/state/task-id")
print "the first task" >"$w/current-task.md"; print "half" >"$w/.context/progress.md"
CWD=$h/Projects/api pibox $h task new
id=$(<"$w/.context/state/task-id")
check "second" same $RC 0
check "a new id" lacks "$id" "$first"
check "the old text in the old task's folder" same "$(<"$w/tasks/$first/task.md")" "the first task"
check "a folder for the new one" has "$w/tasks/$id"
check "progress archived under the new id" same "$(<"$w/.context/archive/${id}_progress.md")" half
check "the template in its place" has "$w/current-task.md"
check "tasks.tsv" same "$(tail -1 "$w/.context/state/tasks.tsv")" "$first"$'\t'"$id"

t "pibox task new moves inbox/ into the old task's folder with a list, like Pi"
mkdir -p "$w/inbox/dumps"; print hello >"$w/inbox/app.log"; print x >"$w/inbox/.DS_Store"
print 1 >"$w/inbox/dumps/a.csv"; print 2 >"$w/inbox/dumps/b.csv"
CWD=$h/Projects/api pibox $h task new
check "ran: $OUT" same $RC 0
check "the log moved" same "$(<"$w/tasks/$id/inbox/app.log")" hello
check "the folder moved" has "$w/tasks/$id/inbox/dumps/b.csv"
check ".DS_Store stays" has "$w/inbox/.DS_Store"
check "inbox emptied" hasnt "$w/inbox/app.log"
listing=$(<"$w/tasks/$id/inbox.md")
check "the list: $listing" contains "$listing" $'# Inbox of task '"$id"$'\n\nMoved here from inbox/ on '
check "the log's line" contains "$listing" $'(a new task started):\n\n- app.log — 6 bytes, sha256 5891b5b522d5df08\n- dumps/ — folder, 2 files'
check "said so" contains "$OUT" "inbox/: 2 moved"

# ------------------------------------------------------------------------------- memory import

h=$(home import)
mkdir -p "$h/Projects/AllServices/backend/svc-one" "$h/Projects/AllServices/svc-two"
pibox $h init >/dev/null
s=$h/mlhs_workspace/OldService
mkdir -p "$s/.context/memory" "$s/.context/state" "$s/.context/archive" "$s/tasks/initial" "$s/tasks/2026-11-01_10-00-00"
print -r -- $'# Project memory\n<!-- hint -->\nSee memory/kafka.md. Entry: src/App.java' >"$s/.context/memory.md"
print "consumers in src/consumer" >"$s/.context/memory/kafka.md"
print -r -- $'# Project rules\n<!-- hint -->\n## Build and tests\n- mvn -B verify' >"$s/.context/AGENTS.md"
print first >"$s/tasks/initial/task.md"; print r >"$s/tasks/2026-11-01_10-00-00/2026-11-02_12-00-00_x_review.md"
print -r -- $'initial\t2026-11-01_10-00-00' >"$s/.context/state/tasks.tsv"; print 2026-11-01_10-00-00 >"$s/.context/state/task-id"
print "first done" >"$s/.context/archive/2026-11-01_10-00-00_progress.md"
print "current" >"$s/current-task.md"; print "current half" >"$s/.context/progress.md"
a=$h/mlhs_workspace/AllServices

t "memory import --at: the old project's notes, its code now in a folder of this one"
CWD=$h/Projects/AllServices pibox $h memory import $h/Projects/OldService --at backend/svc-one
check "succeeds: $OUT" same $RC 0
check "the name from --at" has "$a/.context/memory/svc-one.md"
check "paths start at --at" contains "$(<"$a/.context/memory/svc-one.md")" "relative to ./backend/svc-one"
check "its memory without the hints" lacks "$(<"$a/.context/memory/svc-one.md")" "<!--"
check "links follow its topics" contains "$(<"$a/.context/memory/svc-one.md")" ".context/memory/svc-one-kafka.md"
check "a topic says where its paths start" contains "$(<"$a/.context/memory/svc-one-kafka.md")" "relative to ./backend/svc-one"
check "its rules" has "$a/.context/memory/svc-one-rules.md"
check "finished task with its progress" same "$(<"$a/tasks/svc-one/initial/progress.md")" "first done"
check "its reports" has "$a/tasks/svc-one/2026-11-01_10-00-00/2026-11-02_12-00-00_x_review.md"
check "the task it was on" same "$(<"$a/tasks/svc-one/2026-11-01_10-00-00/task.md")" "current"
check "a line in the rules" same "$(grep -c '^- svc-one (./backend/svc-one)' "$a/.context/AGENTS.md")" 1
check "the source untouched" has "$s/.context/memory.md"

t "memory import refuses a second time; --force replaces the rules' line instead of adding one"
CWD=$h/Projects/AllServices pibox $h memory import $h/Projects/OldService --at backend/svc-one
check "refused" same $RC 1
CWD=$h/Projects/AllServices pibox $h memory import $h/Projects/OldService --at backend/svc-one --force
check "forced" same $RC 0
check "one line" same "$(grep -c '^- svc-one ' "$a/.context/AGENTS.md")" 1

t "memory import: a name from --as made usable, a folder of the same name found, errors"
CWD=$h/Projects/AllServices pibox $h memory import $h/Projects/svc-two --as "Svc  Two!" 2>/dev/null || true
check "no notes there: refused" same $RC 1
cp -R "$s" "$h/mlhs_workspace/svc-two"
CWD=$h/Projects/AllServices pibox $h memory import $h/Projects/svc-two --as "Svc  Two!"
check "succeeds: $OUT" same $RC 0
check "name normalized" has "$a/.context/memory/svc-two.md"
check "./svc-two found" contains "$(<"$a/.context/memory/svc-two.md")" "relative to ./svc-two"
CWD=$h/Projects/AllServices pibox $h memory import $h/Projects/OldService --at nowhere --as x
check "--at must exist" contains "$OUT" "isn't a folder"
CWD=$h/Projects/AllServices pibox $h memory import
check "usage" contains "$OUT" "usage: pibox memory import"

t "memory import of a project without tasks (a counter from 0 must not stop pibox)"
mkdir -p "$h/mlhs_workspace/bare/.context"; print "only memory" >"$h/mlhs_workspace/bare/.context/memory.md"
CWD=$h/Projects/AllServices pibox $h memory import $h/Projects/bare
check "succeeds: $OUT" same $RC 0
check "0 tasks" contains "$OUT" "tasks:  0"

t "memory import of a service worked on in two folders: merged, nothing of one overwrites the other"
for d in old-a old-b; do
  x=$h/mlhs_workspace/$d; mkdir -p "$x/.context/memory" "$x/tasks/initial"
  print -r -- "memory of $d; see memory/db.md" >"$x/.context/memory.md"
  print "db notes of $d" >"$x/.context/memory/db.md"
  print "task of $d" >"$x/tasks/initial/task.md"
done
print "ui notes, another service" >"$a/.context/memory/svc-one-ui.md"     # not this import's
CWD=$h/Projects/AllServices pibox $h memory import $h/Projects/old-a $h/Projects/old-b --at backend/svc-one --force
m=$a/.context/memory
check "succeeds: $OUT" same $RC 0
check "both memories, each in its part" contains "$(<"$m/svc-one.md")" "## From $h/Projects/old-b"
check "a's link to its own topic" contains "$(<"$m/svc-one.md")" "memory of old-a; see .context/memory/svc-one-db.md"
check "b's link to its own, renamed" contains "$(<"$m/svc-one.md")" "memory of old-b; see .context/memory/svc-one-db-2.md"
check "a's topic" contains "$(<"$m/svc-one-db.md")" "db notes of old-a"
check "b's topic, not over a's" contains "$(<"$m/svc-one-db-2.md")" "db notes of old-b"
check "a's task" same "$(<"$a/tasks/svc-one/initial/task.md")" "task of old-a"
check "b's task, not over a's" same "$(<"$a/tasks/svc-one/initial-2/task.md")" "task of old-b"
check "the first import's files went (--force)" hasnt "$m/svc-one-kafka.md"
check "another service's topic stays" has "$m/svc-one-ui.md"
check "the list of what it made" contains "$(<"$a/.context/state/imports/svc-one.txt")" "svc-one-db-2.md"
check "the sources untouched" has "$h/mlhs_workspace/old-a/.context/memory.md"
CWD=$h/Projects/AllServices pibox $h memory import $h/Projects/old-a $h/Projects/old-a --at backend/svc-one --as y
check "the same notes twice: refused" contains "$OUT" "given twice"

# ----------------------------------------------------------------- init --ask: Jira's token check

python3 - "$PORT" >"$TMP/server.log" 2>&1 <<'EOF' &
import http.server, sys
class H(http.server.BaseHTTPRequestHandler):
    def do_GET(self):
        ok = self.headers.get("Authorization") in ("Bearer good", "Basic bWVAeDpnb29k")
        sys.stdout.write(("proxy " if self.path.startswith("http://") else "direct ") + self.path + "\n"); sys.stdout.flush()
        if ok and "/rest/api/content/" in self.path:     # Confluence: page 123 exists, no other
            found = "/rest/api/content/123?" in self.path
            self.send_response(200 if found else 404); self.end_headers()
            if found:
                self.wfile.write(b'{"id": "123", "title": "Agent notes", "space": {"key": "DEV"}}')
            return
        self.send_response(200 if ok else 401); self.end_headers()
    def log_message(self, *a): pass
http.server.HTTPServer(("127.0.0.1", int(sys.argv[1])), H).serve_forever()
EOF
SERVER=$!
for i in {1..50}; do curl -s -o /dev/null "http://127.0.0.1:$PORT/" && break; sleep 0.1; done
functions_of ask_services ask_write_parents mac_get page_id >"$TMP/ask.zsh"
sed -i.bak 's/^  \[\[ -t 0 && -t 1 \]\] || return 0$/  :/' "$TMP/ask.zsh"
ask() {   # ask <home> <mac proxy port> <no proxy yaml> <answers…>: output in OUT
  local h=$1 mac=$2 np=$3; shift 3
  yq -i ".network.mac_proxy_port = \"$mac\" | .network.upstream_no_proxy = $np" "$h/.pi-sandbox/config.yaml"
  : >"$TMP/server.log"
  OUT=$(print -rl -- "$@" | HOME=$h zsh -c "setopt err_exit no_unset pipe_fail; SB=\$HOME/.pi-sandbox; CONFIG=\$SB/config.yaml; source $TMP/ask.zsh; ask_services --ask" 2>&1) && RC=0 || RC=$?
}

t "init --ask checks the token through the Mac's proxy, keeps the config private, prints nothing else"
h=$(home ask)
ask $h $PORT "[]" "http://jira.example/jira" "good" "http://wiki.example/wiki" "me@x:good"
check "succeeds: $OUT" same $RC 0
check "Jira accepted (curl got -x and the proxy as two arguments)" contains "$OUT" "Jira accepts the token"
check "Cloud token as Basic" contains "$OUT" "Confluence accepts the token"
check "through the proxy" contains "$(<"$TMP/server.log")" "proxy http://jira.example/jira/rest/api/2/myself"
check "no variables printed (local in a loop)" lacks "$OUT" "np="
check "saved" same "$(yq '.extensions.jira_token' "$h/.pi-sandbox/config.yaml")" good
check "only you can read it" same "$(stat -c %a "$h/.pi-sandbox/config.yaml" 2>/dev/null || stat -f %Lp "$h/.pi-sandbox/config.yaml")" 600

t "init --ask: upstream_no_proxy goes directly; a refused token and no answer are told"
ask $h 1 '["127.0.0.1"]' "http://127.0.0.1:$PORT" "good" "-"
check "directly: $OUT" contains "$(<"$TMP/server.log")" "direct /rest/api/2/myself"
ask $h "" "[]" "" "bad" ""
check "401 told" contains "$OUT" "refused the token (401)"
ask $h "" "[]" "http://127.0.0.1:1/x" "good" ""
check "no answer: curl's reason" contains "$OUT" "curl: (7)"
ask $h "" "[]" "" "" "-"
check "Enter keeps, - removes" same "$(yq '.extensions.jira_url' "$h/.pi-sandbox/config.yaml")" "http://127.0.0.1:1/x"

t "init --ask asks for the Confluence pages the agent may write below, looks each up, saves their ids"
h=$(home pages)
ask $h "" "[]" "" "http://127.0.0.1:$PORT/wiki" "good" "abc" "123 http://127.0.0.1:$PORT/wiki/pages/viewpage.action?pageId=777,123"
check "succeeds: $OUT" same $RC 0
check "a word that is no page is asked again" contains "$OUT" "'abc' is not a page id"
check "its title from Confluence" contains "$OUT" "123: Agent notes (space DEV)"
check "an unknown page is told" contains "$OUT" "page 777 doesn't exist"
check "saved, each once" same "$(yq -o json -I0 '.extensions.confluence_write_parents' "$h/.pi-sandbox/config.yaml")" '["123","777"]'
check "the config is valid for pibox" same "$(yq '.extensions.confluence_write_parents | tag' "$h/.pi-sandbox/config.yaml")" '!!seq'
ask $h "" "[]" "" "" "" ""
check "Enter keeps them" same "$(yq -o json -I0 '.extensions.confluence_write_parents' "$h/.pi-sandbox/config.yaml")" '["123","777"]'
ask $h "" "[]" "" "" "" "-"
check "- makes Confluence read-only again" same "$(yq -o json -I0 '.extensions.confluence_write_parents' "$h/.pi-sandbox/config.yaml")" '[]'
check "remembered as asked" contains "$(<"$h/.pi-sandbox/.asked")" "confluence-write"
OUT=$(HOME=$h zsh -c "setopt err_exit no_unset pipe_fail; SB=\$HOME/.pi-sandbox; CONFIG=\$SB/config.yaml; source $TMP/ask.zsh; ask_write_parents ''" </dev/null 2>&1)
check "not asked again without --ask" lacks "$OUT" "Page ids"

# ------------------------------------------------------------------------------------------ done
print
if (( failed )); then print -r -- "$failed check(s) failed in $passed test(s)"; exit 1; fi
print -r -- "all $passed tests passed"

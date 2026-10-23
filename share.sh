#!/usr/bin/env bash
# Build a folder of this project that is safe to hand to somebody else.
#
#   ./share.sh                      -> ../minewatch-share/ and a .zip
#   ./share.sh /path/to/folder      -> that folder
#   ./share.sh --with-decks         -> include the pitch presentations too
#   ./share.sh --no-zip             -> folder only
#
# WHAT IT COPIES, AND WHY THAT DEFINITION. Exactly the files git TRACKS, and
# nothing else. Not a hand-written exclude list: .gitignore already names
# every secret and every runtime artefact in this project -- .env, the TLS
# private key, the uploaded documents, the filed returns -- and a second list
# here would drift from it, silently, in the direction of including something.
# `git ls-files` cannot drift, because a new secret added to .gitignore stops
# being tracked and therefore stops being copied, with nobody remembering.
#
# WHAT IT LEAVES OUT ON PURPOSE:
#
#   .git/            119 MB, and it carries .presentation-build/rfp/*.pptx in
#                    its history. DECISIONS.md D6 records what a bid document
#                    in git history already cost this project once: the
#                    repository was public, a PDF was committed and deleted,
#                    and deleting does not remove it. Do not hand anybody a
#                    clone unless you mean to hand them the history.
#   .env             the ports this machine chose, and any credential set.
#   deploy/tls/      a PRIVATE KEY. Never copy one anywhere.
#   node_modules/    64 MB, rebuilt by `npm install`.
#   data/imagery/*.tif  32 MB of rasters; the manifest is kept.
#   presentation-output/  four pitch decks, 9.1 MB. Tracked, so they would
#                    come along by default -- which is the point: somebody
#                    asking for "the project" means the thing that runs, not
#                    the sales material. --with-decks puts them back.
#   gis/             1.4 MB, 24 files: a SUPERSEDED earlier prototype of this
#                    same platform. Shipping two versions of the thing is how
#                    a recipient ends up running the wrong one.
#
# AND IT CHECKS WHAT IT PRODUCED. A share script that does not look at its own
# output is how the PDF got out the first time.
set -uo pipefail
cd "$(dirname "${BASH_SOURCE[0]}")" || exit 1

BOLD=$'\033[1m'; GREEN=$'\033[32m'; RED=$'\033[31m'; DIM=$'\033[2m'; OFF=$'\033[0m'
ok()   { printf '  %s✓%s %s\n' "$GREEN" "$OFF" "$*"; }
bad()  { printf '  %s✗%s %s\n' "$RED" "$OFF" "$*"; }
step() { printf '\n%s%s%s\n' "$BOLD" "$*" "$OFF"; }
dim()  { printf '    %s%s%s\n' "$DIM" "$*" "$OFF"; }

ZIP=1; DECKS=0; DEST=""
for a in "$@"; do
    case "$a" in
        --zip)        ZIP=1 ;;
        --no-zip)     ZIP=0 ;;
        --with-decks) DECKS=1 ;;
        -*)  echo "usage: ./share.sh [folder] [--with-decks] [--no-zip]"; exit 1 ;;
        *)   DEST="$a" ;;
    esac
done

# Tracked, and still left out unless asked for. See the header.
EXCLUDE_PREFIXES="gis/"
[ "$DECKS" = 1 ] || EXCLUDE_PREFIXES="$EXCLUDE_PREFIXES presentation-output/"

# ANY .pptx or .docx, wherever it sits -- not just the ones under
# presentation-output/. The first version of this excluded that folder by
# name and the check then caught coalfield-platform/MineWatch-how-it-works.pptx
# sitting on its own, which the folder rule would never have found. Matching
# the file type is the rule that holds when somebody puts the next deck
# somewhere new.
EXCLUDE_DOCS=0
[ "$DECKS" = 1 ] || EXCLUDE_DOCS=1
DEST="${DEST:-../minewatch-share}"

git rev-parse --is-inside-work-tree >/dev/null 2>&1 || {
    bad "This is not a git checkout, so there is no list of tracked files to
    copy from. Nothing has been written."; exit 1; }

step "Collecting the files git tracks"
keep() {  # drop anything under an excluded prefix, or any document
    local f=$1 p
    for p in $EXCLUDE_PREFIXES; do
        case "$f" in "$p"*) return 1 ;; esac
    done
    if [ "$EXCLUDE_DOCS" = 1 ]; then
        case "$f" in *.pptx|*.docx|*.pdf) return 1 ;; esac
    fi
    return 0
}
total=$(git ls-files | wc -l | tr -d ' ')
count=0
while IFS= read -r f; do keep "$f" && count=$((count + 1)); done < <(git ls-files)
ok "$count of $total tracked file(s)"
for p in $EXCLUDE_PREFIXES; do
    n=$(git ls-files "$p" | wc -l | tr -d ' ')
    [ "$n" -gt 0 ] && dim "left out: $p ($n files)"
done
if [ "$EXCLUDE_DOCS" = 1 ]; then
    while IFS= read -r d; do
        case "$d" in presentation-output/*|gis/*) continue ;; esac
        dim "left out: $d  (--with-decks keeps it)"
    done < <(git ls-files '*.pptx' '*.docx' '*.pdf')
fi
[ "$DECKS" = 1 ] && dim "INCLUDING the pitch decks, because --with-decks was given"

if [ -e "$DEST" ]; then
    printf '  %s already exists. Type REPLACE to overwrite it: ' "$DEST"
    read -r answer
    [ "$answer" = "REPLACE" ] || { echo "  cancelled"; exit 0; }
    rm -rf "$DEST"
fi
mkdir -p "$DEST" || exit 1

# -z and -0 so a filename with a space or a newline in it cannot split.
git ls-files -z | while IFS= read -r -d '' f; do
    keep "$f" || continue
    mkdir -p "$DEST/$(dirname "$f")"
    cp -p "$f" "$DEST/$f"
done
ok "copied to $DEST"

step "Checking what was produced"
problems=0

# 1. The things that must never be in it, by path.
while read -r pattern what; do
    hits=$(find "$DEST" -path "*$pattern*" -not -name '*.example' 2>/dev/null | head -3)
    if [ -n "$hits" ]; then
        bad "$what is in the bundle:"; printf '      %s\n' $hits; problems=1
    else
        ok "no $what"
    fi
done <<'FORBIDDEN'
.git/ git history
node_modules/ node_modules
FORBIDDEN

for ext in pem key p12 pfx; do
    hits=$(find "$DEST" -name "*.$ext" 2>/dev/null | head -3)
    if [ -n "$hits" ]; then
        bad "a .$ext file is in the bundle:"; printf '      %s\n' $hits; problems=1
    fi
done
[ "$problems" = 0 ] && ok "no key or certificate files"

envs=$(find "$DEST" -name '.env' -o -name '*.env' 2>/dev/null \
       | grep -v '\.env\.example$' | head -3)
if [ -n "$envs" ]; then
    bad "an environment file is in the bundle:"; printf '      %s\n' $envs; problems=1
else
    ok "no .env (only .env.example, which is documentation)"
fi

# 2. By CONTENT, not just by name. A key does not have to be called .pem.
step "Looking inside the files"
leaks=$(grep -rlE 'BEGIN (RSA |EC |OPENSSH |PGP )?PRIVATE KEY' "$DEST" 2>/dev/null | head -5)
if [ -n "$leaks" ]; then
    bad "a private key BLOCK is inside these files:"; printf '      %s\n' $leaks
    problems=1
else
    ok "no private key blocks"
fi

# The three demo passwords are SUPPOSED to be here -- the realm ships with
# them and START-HERE.md says so. Anything else that looks like a credential
# is not.
# A VALUE, not a variable. `APP_PASSWORD="${MINEWATCH_APP_PASSWORD:-app}"`
# is the correct wiring -- check_secrets.py asserts credentials come from the
# environment -- and flagging it on every run would train anyone reading this
# output to skip the whole section, which is the same failure as a budget
# that always passes. The negative lookahead drops anything whose value
# starts with $ or ${.
suspect=$(grep -rlnP '(aws_secret|api[_-]?key\s*[:=]\s*["\x27][^$"\x27]{8,}|bearer [A-Za-z0-9._-]{30,}|password["\x27]?\s*[:=]\s*["\x27](?!\$)[^"\x27]{12,})' \
          "$DEST" --include='*.py' --include='*.js' --include='*.jsx' \
          --include='*.yml' --include='*.json' --include='*.sh' 2>/dev/null \
          | grep -v node_modules | head -5)
if [ -n "$suspect" ]; then
    printf '  %s!%s worth a look before sending — these mention a key or a long password:\n' "$BOLD" "$OFF"
    printf '      %s\n' $suspect
    dim "the three demo passwords (exec/area/field) are expected; anything else is not"
else
    ok "nothing that reads like a credential"
fi

if [ "$DECKS" = 0 ]; then
    decks=$(find "$DEST" \( -name '*.pptx' -o -name '*.docx' \) 2>/dev/null | head -3)
    if [ -n "$decks" ]; then
        bad "a presentation or document is still in the bundle:"
        printf '      %s\n' $decks; problems=1
    else
        ok "no pitch decks or documents"
    fi
fi
if [ -d "$DEST/gis" ]; then
    bad "the superseded gis/ prototype is still in the bundle"; problems=1
else
    ok "no superseded prototype"
fi

size=$(du -sh "$DEST" 2>/dev/null | cut -f1)
files=$(find "$DEST" -type f | wc -l | tr -d ' ')

if [ "$problems" != 0 ]; then
    step "NOT SAFE TO SEND"
    bad "Something above should not be in a bundle. $DEST has been left in"
    bad "place so you can look at it. Do not send it until it is clean."
    exit 1
fi

if [ "$ZIP" = 1 ]; then
    step "Zipping"
    (cd "$(dirname "$DEST")" && zip -qr "$(basename "$DEST").zip" "$(basename "$DEST")")
    ok "$(cd "$(dirname "$DEST")" && pwd)/$(basename "$DEST").zip"
fi

cat <<DONE

${BOLD}Ready to send.${OFF}  $DEST — $files files, $size

  ${BOLD}They need:${OFF} Docker Desktop. Nothing else.
  ${BOLD}They run:${OFF}

      cd $(basename "$DEST")
      ./demo.sh start

  First run is about 8 minutes: it builds the images and seeds the database.
  DEMO.md has the rest — the logins, what to show, and what each failure
  looks like.

  ${DIM}Left out on purpose: the git history (it carries RFP presentations),
  .env, the TLS private key, node_modules, and 32 MB of GeoTIFFs. The first
  two of those are why this script exists; the rest just make it smaller.${OFF}
DONE

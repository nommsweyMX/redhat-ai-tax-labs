#!/bin/sh
# AI Solution Showcase: self-extracting bundle for Linux and macOS.
#
#   sh ai-asa-bscalio.261210.sh                 extract to $HOME/ai-asa-bscalio.261210 and open it (sh -x to trace)
#   sh ai-asa-bscalio.261210.sh /some/folder    extract there instead
#   sh ai-asa-bscalio.261210.sh --no-open       extract only
#
# The pages are plain files. When python3 is present they are served from
# http://127.0.0.1:<port>/ so that every page works; otherwise index.html is
# opened as a file. Chrome is preferred; the default browser is the fallback.
# The payload after the __PAYLOAD__ line is a gzip-compressed tar archive.
NAME="__NAME__"
SELF="$0"
case "$SELF" in
  /*) ;;
  *) SELF="$PWD/$SELF" ;;
esac
TARGET=""
NOOPEN=0
for a in "$@"; do
  if [ "$a" = "--no-open" ]; then NOOPEN=1; else TARGET="$a"; fi
done
[ -n "$HOME" ] || HOME=/tmp
[ -n "$TARGET" ] || TARGET="$HOME/$NAME"
case "$TARGET" in
  /*) ;;
  *) TARGET="$PWD/$TARGET" ;;
esac
PAYLOAD_LINE=__PAYLOAD_LINE__
if ! command -v tar >/dev/null 2>&1; then echo "tar is required"; exit 1; fi
mkdir -p "$TARGET" || { echo "cannot create $TARGET"; exit 1; }
echo "AI Solution Showcase: extracting to $TARGET ..."
tail -n +"$PAYLOAD_LINE" "$SELF" | tar -xzf - -C "$TARGET" || { echo "extraction failed"; exit 1; }
[ -f "$TARGET/index.html" ] || { echo "index.html missing after extraction"; exit 1; }
echo "Extracted. Open $TARGET/index.html in Chrome, or run this script again to reopen."
[ "$NOOPEN" = "1" ] && exit 0

open_url() {
  u="$1"
  if command -v google-chrome >/dev/null 2>&1; then google-chrome "$u" >/dev/null 2>&1 &
  elif command -v google-chrome-stable >/dev/null 2>&1; then google-chrome-stable "$u" >/dev/null 2>&1 &
  elif command -v chromium >/dev/null 2>&1; then chromium "$u" >/dev/null 2>&1 &
  elif command -v chromium-browser >/dev/null 2>&1; then chromium-browser "$u" >/dev/null 2>&1 &
  elif [ -d "/Applications/Google Chrome.app" ]; then open -a "Google Chrome" "$u"
  elif command -v xdg-open >/dev/null 2>&1; then xdg-open "$u" >/dev/null 2>&1 &
  elif command -v open >/dev/null 2>&1; then open "$u"
  else echo "No browser found. Open $u in Chrome."; return 1
  fi
  echo "Opened $u"
}

if command -v python3 >/dev/null 2>&1; then
  PORT=""
  for p in 8765 8766 8767 8768 8769 8770; do
    if python3 -c "import socket,sys; s=socket.socket(); s.bind(('127.0.0.1',$p)); s.close()" >/dev/null 2>&1; then PORT="$p"; break; fi
  done
  if [ -n "$PORT" ]; then
    ( cd "$TARGET" && nohup python3 -m http.server "$PORT" --bind 127.0.0.1 >".server.log" 2>&1 & )
    sleep 1
    echo "Serving $TARGET at http://127.0.0.1:$PORT/ (python3 http.server, this terminal can be closed; stop it with: pkill -f 'http.server $PORT')"
    open_url "http://127.0.0.1:$PORT/"
    exit 0
  fi
fi
open_url "file://$TARGET/index.html"
exit 0
__PAYLOAD__

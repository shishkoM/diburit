#!/bin/bash
# מפרסם גרסה בגיטלאב: קוד, קבצים, עמוד גרסה, ובסוף latest.json שמודיע לתוכנות שיש עדכון.
# usage: release.sh <תיקייה עם Setup.exe ו-Portable.exe> <קובץ טקסט: מה חדש>
# צריך glab מחובר לחשבון, וקוד שכבר נשמר ב-git
set -e
dist="$(cd "$1" && pwd)"; notes="$(cd "$(dirname "$2")" && pwd)/$(basename "$2")"; cd "$(dirname "$0")/.."; export PYTHONUTF8=1
v=$(sed -n 's/^VERSION = "\([0-9.]*\)\.0".*/\1/p' app/setup_bridge.py); [ -n "$v" ]
P='projects/YAHBDK%2Fdiburit'; pkg="$P/packages/generic/diburit/$v"; site="https://gitlab.com/api/v4/$pkg"
[ -z "$(git status --porcelain)" ] || { echo "יש שינויים שלא נשמרו ב-git"; exit 1; }
if glab api "$P/releases/v$v" >/dev/null 2>&1; then echo "גרסה $v כבר פורסמה"; exit 1; fi
push() { git -c credential.helper= -c credential.helper='!glab auth git-credential' push "$@"; }
push origin HEAD:main
sum() { sha256sum "$1" | cut -d' ' -f1; }
for x in Setup Portable; do
  # כבר עלה בניסיון קודם שנעצר באמצע
  if [ "$(curl -sfL "$site/Diburit-$x.exe" | sha256sum | cut -d' ' -f1)" = "$(sum "$dist/$x.exe")" ]; then echo "already there $x"; continue; fi
  glab api --method PUT "$pkg/Diburit-$x.exe" --input "$dist/$x.exe" -H "Content-Type: application/octet-stream" >/dev/null
  # מה שיורדים הוא בדיוק מה שנבנה
  [ "$(curl -sfL "$site/Diburit-$x.exe" | sha256sum | cut -d' ' -f1)" = "$(sum "$dist/$x.exe")" ] || { echo "הקובץ $x לא עלה כמו שצריך"; exit 1; }
  echo "uploaded $x"
done
"${PYTHON:-python}" - "$v" "$site" "$notes" "$dist" <<'PY'
import hashlib, json, os, sys
v, site, notes, dist = sys.argv[1:]; text = open(notes, encoding="utf-8").read().strip(); out = {"version": v, "notes": text}
for key, name in (("setup", "Setup"), ("portable", "Portable")):
    data = open(os.path.join(dist, name + ".exe"), "rb").read(); out[key] = {"url": f"{site}/Diburit-{name}.exe", "sha256": hashlib.sha256(data).hexdigest(), "size": len(data)}
json.dump(out, open("latest.json", "w", encoding="utf-8", newline="\n"), ensure_ascii=False, indent=2)
links = [{"name": n, "url": out[k]["url"], "link_type": "package", "direct_asset_path": "/" + f} for n, k, f in (("דיבורית - התקנה", "setup", "Diburit-Setup.exe"), ("דיבורית - ניידת", "portable", "Diburit-Portable.exe"))]
body = f"<div dir=\"rtl\">\n\nנוצר על ידי @YAHBDK\n\n{text}\n\n</div>\n\nSHA-256:\n\n- Diburit-Setup.exe `{out['setup']['sha256']}`\n- Diburit-Portable.exe `{out['portable']['sha256']}`\n"
json.dump({"tag_name": "v" + v, "ref": "main", "name": "דיבורית " + v.removesuffix(".0"), "description": body, "assets": {"links": links}}, open(os.path.join(dist, "release.json"), "w", encoding="utf-8"), ensure_ascii=False)
PY
glab api --method POST "$P/releases" --input "$dist/release.json" -H "Content-Type: application/json" >/dev/null; echo "release v$v"
git add latest.json; git commit -q -m "גרסה $v זמינה לעדכון" -m "$COMMIT_TRAILER"; push origin HEAD:main
echo "DONE $v"

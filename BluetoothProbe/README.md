# Diburit Bluetooth Probe

כלי אבחון ייעודי ל-macOS ולמחשבי Apple Silicon (M1–M4). הכלי בודק זיהוי התקני Bluetooth מצומדים, פתיחת שירות HFP, פתיחת ערוץ שמע SCO ובקשת העברת שמע למחשב.

## דרישות

- macOS 12 Monterey ומעלה.
- Mac עם Apple Silicon.
- טלפון מצומד למחשב דרך הגדרות Bluetooth.
- Xcode Command Line Tools.

## בנייה והפעלה

1. חלצו את תיקיית `BluetoothProbe`.
2. פתחו Terminal.
3. עברו לתיקייה:
   ```bash
   cd /path/to/BluetoothProbe
   ```
4. התקינו כלי פיתוח אם צריך:
   ```bash
   xcode-select --install
   ```
5. בנו את האפליקציה:
   ```bash
   chmod +x build-mac.sh
   ./build-mac.sh
   ```
6. הפעילו:
   ```bash
   open DiburitBluetoothProbe.app
   ```
7. אשרו הרשאת Bluetooth אם macOS מבקש זאת.

## בדיקה

1. ודאו שהטלפון מצומד למאק.
2. לחצו על **רענן התקנים** ובחרו את הטלפון.
3. לחצו על **התחבר לשירות HFP** והמתינו לאירוע החיבור.
4. לחצו על **בדוק חיבור שמע SCO**.
5. אם SCO נפתח, לחצו על **העבר שמע למחשב**.
6. בצעו שיחת ניסיון מהטלפון ובדקו אם השמע והמיקרופון עוברים דרך המאק.
7. לחצו על **העתק יומן** ושלחו את היומן לצורך ניתוח.

## מה הכלי אינו עושה

הכלי אינו מחייג, עונה או מנתק שיחות. הוא אינו מקליט שיחות. הצלחת פתיחת SCO אינה מוכיחה לבדה שהמיקרופון והרמקולים פועלים כראוי; יש לבצע שיחת ניסיון ולבדוק בפועל.

## בנייה אוטומטית ב-GitHub

הקובץ `.github/workflows/macos-bluetooth-probe.yml` בונה את האפליקציה ב-runner של macOS ומעלה ZIP להורדה כ-Artifact של GitHub Actions.

## הערה טכנית

הכלי משתמש ב-Apple IOBluetooth framework: `IOBluetoothDevice.pairedDevices()`, `IOBluetoothHandsFreeDevice`, `connect()`, `connectSCO()` ו-`transferAudioToComputer()`. תוצאות בפועל תלויות בדגם הטלפון, בגרסת macOS ובהרשאות המערכת.


## Build status

The macOS build is executed by GitHub Actions on an Apple Silicon-compatible macOS runner. Download the ZIP from the workflow run's Artifacts section after a successful run.

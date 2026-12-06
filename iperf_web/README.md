# iperf3 Traffic Generator – גרסת Web

ה-Jetson מריץ שרת web קטן ואת הבדיקות. במחשב Windows פותחים דפדפן, ולא צריך להתקין שום דבר.

```
 מחשב Windows  192.168.1.180              Jetson  192.168.1.100
 ┌──────────────────────────┐   כבל LAN   ┌───────────────────────────┐
 │ דפדפן  ─────────────────────────────────▶ iperf_web.py  (פורט 8080) │
 │ start_server.bat (iperf3 -s) ◀── תעבורה ─ iperf3 -c                 │
 └──────────────────────────┘             └───────────────────────────┘
```

| תיקייה | מעתיקים ל | תוכן |
|---|---|---|
| `windows\` | כל מחשב Windows | `iperf3.exe`, `cygwin1.dll`, `start_server.bat`, `setup_network.bat` |
| `jetson/` | ה-Jetson | `iperf_web.py`, `run_web.sh`, `setup_network.sh`, `install_autostart.sh` |

---

## הגדרה ראשונה (פעם אחת לכל מכשיר)

### Windows
1. מעתיקים את התיקייה `windows` למחשב.
2. מחברים את הכבל ל-Jetson.
3. לוחצים פעמיים על **`setup_network.bat`** ומאשרים את חלון ההרשאות (UAC).
   - הסקריפט מציג את כרטיסי הרשת הקוויים ושואל באיזה מהם מחובר הכבל.
   - הוא מגדיר IP קבוע `192.168.1.180/24`, ופותח ב-Firewall את פורט 5201 (TCP ו-UDP) ואת ping.
   - צריך הרשאות מנהל. ה-Wi-Fi והאינטרנט לא מושפעים.

### Jetson
מעתיקים את התיקייה `jetson` (למשל ל-`~/iperf_web`) ומריצים:
```bash
cd ~/iperf_web
chmod +x *.sh
sudo apt install -y iperf3      # אם עדיין לא מותקן
./setup_network.sh              # IP קבוע 192.168.1.100/24, נשמר גם אחרי הפעלה מחדש
```

---

## הרצת בדיקה (כל פעם)

1. **Jetson:** מריצים `./run_web.sh`. הסקריפט מדפיס את הכתובות שאפשר לפתוח.
2. **Windows:** לוחצים פעמיים על **`start_server.bat`**. משאירים את החלון פתוח.
3. **Windows:** פותחים דפדפן בכתובת **http://192.168.1.100:8080**.
4. בדף בוחרים Preset או ממלאים פרמטרים, ולוחצים **Start**.

### מה יש בדף
- **Client / Server:** התפקיד של ה-Jetson. ברירת המחדל היא Client, וה-PC הוא השרת.
- **Reverse (-R):** ה-PC שולח וה-Jetson מקבל, בלי להחליף תפקידים.
- **Show server's results:** ב-UDP, איבוד חבילות ו-Jitter נמדדים אצל המקבל. כשהאפשרות מסומנת, הם מופיעים גם בגרף (קו אדום מקווקו) ובשורת ה-Final.
- **Duration 0:** ריצה בלי הגבלת זמן. כפתור **Stop** עוצר אותה, ו-iperf3 מדפיס סיכום.
- **Save log / Export CSV:** הקבצים נשמרים במחשב שבו פתוח הדפדפן.
- כמה דפדפנים יכולים לצפות באותה בדיקה בו-זמנית. בכל רגע רצה בדיקה אחת בלבד.
- ההגדרות האחרונות נשמרות ב-Jetson, בקובץ `~/.iperf_web.json`.

### אופציונלי: הפעלה אוטומטית כשה-Jetson נדלק
```bash
./install_autostart.sh
```
אחרי זה לא צריך להריץ את `run_web.sh` בכל פעם. כדי להסיר:
`sudo systemctl disable --now iperf-web`

---

## פתרון תקלות

| תסמין | מה לבדוק |
|---|---|
| הדף לא נפתח | האם `run_web.sh` רץ ב-Jetson? מה-PC: `ping 192.168.1.100`. אם `ufw` פעיל ב-Jetson: `sudo ufw allow 8080/tcp` |
| `unable to connect to server` | האם `start_server.bat` פתוח? האם `setup_network.bat` רץ עד הסוף (Firewall)? |
| ה-Jetson לא עונה ל-ping | מריצים שוב `./setup_network.sh` ב-Jetson ומוודאים שהכבל מחובר לשני הצדדים |
| `Disconnected` בראש הדף | שרת ה-web ב-Jetson נעצר. מריצים שוב `./run_web.sh` |
| DSCP לא מסומן כש-Windows שולח | מייבאים את `Win7DSCPOverride.reg`, מגדירים Policy-based QoS ומפעילים מחדש (case #7 בדף העזר) |

- כדי להשתמש ב-IP אחר: `./setup_network.sh 10.0.0.2/24` ב-Jetson, ובצד Windows ממלאים את ה-Server IP בדף בהתאם.
- הקוד משתמש רק בספרייה הסטנדרטית של Python (3.6 ומעלה). לא צריך `pip` ולא צריך אינטרנט.

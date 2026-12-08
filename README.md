# Traffic Generator – Jetson TX2 ↔ Windows

כלים לבדיקת רשת בין מחשב Windows ל-Jetson TX2 שמחוברים בכבל LAN ישיר
(PC `192.168.1.180`, Jetson `192.168.1.100`).

| תיקייה | מה זה | מדריך |
|---|---|---|
| [`iperf_web/`](iperf_web/) | בדיקות iperf3 (TCP/UDP, DSCP, רוחב פס) מממשק web שרץ על ה-Jetson | [iperf_web/README.md](iperf_web/README.md) |
| [`video_stream/`](video_stream/) | הזרמת וידאו בשני הכיוונים (PC → Jetson ו-Jetson → PC) ב-RTP, עם מדדי אובדן וסדר בזמן אמת | [video_stream/README.md](video_stream/README.md) |

בכל תיקייה יש `windows\` (מה שרץ על ה-PC) ו-`jetson/` (מה שמועתק ל-Jetson).

## העברה ל-Jetson

[`deploy\deploy_jetson.bat`](deploy/) מעתיק את התיקיות `jetson/` של שני הכלים ל-Jetson:

| תיקייה אצלך | תיקייה ב-Jetson |
|---|---|
| `iperf_web\jetson\` | `~/Desktop/iperf_gui/jetson_web/` |
| `video_stream\jetson\` | `~/video_stream/` |

- לפני ההעתקה הוא שומר גיבוי של הגרסה הקודמת ב-`~/.deploy_backups/` (5 הגיבויים האחרונים לכל כלי).
- אחרי ההעתקה הוא בודק לכל קובץ שה-md5 ב-Jetson זהה לקובץ אצלך.
- ב-Jetson נשמר הקובץ `.deployed_version` בכל תיקייה, עם מספר הגרסה וה-commit שהותקנו.
- אם ה-Jetson כבר מעודכן, לא מועתק כלום.
- צריך SSH בלי סיסמה לכינוי `jetson`. מגדירים אותו פעם אחת עם `video_stream\windows\setup_ssh.bat`.
- הכינוי מצביע על כתובת ה-LAN של ה-Jetson. כשהוא לא עונה (למשל כשה-PC מוגדר ל-RF), הסקריפט מתחבר דרך כתובת הניהול `10.99.0.2` על הכבל הישיר.

```powershell
deploy\deploy_jetson.bat                 # התקנת הגרסה שבתיקייה הזו
deploy\deploy_jetson.bat -Status         # רק השוואה, בלי לשנות כלום
deploy\deploy_jetson.bat -Rollback       # חזרה לגרסה הקודמת (הגיבוי האחרון)
deploy\deploy_jetson.bat -Restart        # גם הפעלה מחדש של iperf_web (מבקש סיסמת sudo של ה-Jetson)
deploy\deploy_jetson.bat -Tool iperf_web # רק כלי אחד: iperf_web או video_stream
```

**iperf_web** ממשיך להריץ את הקוד הישן עד שמפעילים אותו מחדש. אפשר להריץ עם `-Restart`, או בטרמינל של ה-Jetson: Ctrl+C ואז `sudo bash run_web.sh`.
עם `-Restart` השרת עולה ברקע, בלי חלון טרמינל, והפלט שלו נכתב ל-`/tmp/iperf_web.log` ב-Jetson. אם הוגדר כשירות (`install_autostart.sh`), מופעל מחדש השירות.
**video_stream** לא צריך הפעלה מחדש: ההרצה הבאה של `jetson_receiver.bat` או `jetson_sender.bat` כבר משתמשת בגרסה החדשה.

## גרסאות

- הגרסה הנוכחית כתובה בקובץ [`VERSION`](VERSION). גרסה אחת לכל הריפו.
- מה השתנה בכל גרסה: [`CHANGELOG.md`](CHANGELOG.md).
- כל גרסה מסומנת ב-tag `vX.Y.Z` ומופיעה ב-Releases של GitHub.

### איך מוציאים גרסה חדשה

1. משנים את הקוד.
2. מעדכנים את המספר ב-`VERSION`:
   `PATCH` לתיקון באג, `MINOR` ליכולת חדשה, `MAJOR` לשינוי שדורש להגדיר מחדש.
3. מוסיפים פסקה ל-`CHANGELOG.md`.
4. מבצעים commit, tag ו-push:

   ```powershell
   git commit -am "Release vX.Y.Z"
   git tag vX.Y.Z
   git push origin main --tags
   gh release create vX.Y.Z --notes "..."
   ```
5. מעבירים ל-Jetson: `deploy\deploy_jetson.bat`.

## רישיונות של רכיבים חיצוניים

`iperf3.exe` ו-`cygwin1.dll` מגיעים מפרויקטים חיצוניים. פרטים ב-[`THIRD_PARTY.md`](THIRD_PARTY.md).

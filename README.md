# Traffic Generator – Jetson TX2 ↔ Windows

כלים לבדיקת רשת בין מחשב Windows ל-Jetson TX2 שמחוברים בכבל LAN ישיר
(PC `192.168.1.180`, Jetson `192.168.1.100`).

| תיקייה | מה זה | מדריך |
|---|---|---|
| [`iperf_web/`](iperf_web/) | בדיקות iperf3 (TCP/UDP, DSCP, רוחב פס) מממשק web שרץ על ה-Jetson | [iperf_web/README.md](iperf_web/README.md) |
| [`video_stream/`](video_stream/) | הזרמת וידאו בשני הכיוונים (PC → Jetson ו-Jetson → PC) ב-RTP, עם מדדי אובדן וסדר בזמן אמת | [video_stream/README.md](video_stream/README.md) |

בכל תיקייה יש `windows\` (מה שרץ על ה-PC) ו-`jetson/` (מה שמועתק ל-Jetson).

## האפליקציה

**`TrafficGenerator.bat`** (בתיקייה הראשית) פותח חלון אחד לכל התהליך: הגדרת רשת, הפעלת השרת, דף הבדיקה וכלי ה-Jetson.
- לא צריך להתקין כלום, וגם לא Python. הסקריפט `app\TrafficGenerator.ps1` מקמפל את הקוד (`app\src`) בעזרת ה-C# שמגיע עם Windows, ופותח את הממשק (`app\web`) בחלון של Edge.
- סוגרים את החלון והאפליקציה נסגרת, כולל שרת ה-iperf3. אם סקריפט באמצע עבודה (למשל שינוי רשת), היא מחכה שיסתיים.
- כל קובצי ה-`.bat` הקיימים ממשיכים לעבוד כמו קודם. האפליקציה מריצה אותם ברקע ומציגה את ההתקדמות שלהם.

| מסך | מה יש בו |
|---|---|
| **Dashboard** | מפת החיבור (PC, Jetson, ובפרופיל RF גם GDT ו-ADT) עם מצב כל קישור, מתעדכן כל 3 שניות. מתחתיה נתונים חיים: התעבורה בכרטיס הרשת של המחשב (נכנס/יוצא, גרף של 60 שניות), ההשהיה ל-GDT ול-Jetson, ומהירות הכרטיס. כפתורי Setup network ו-Start server. |
| **Network** | הפרופילים LAN ו-RF ועריכת הערכים שלהם (אותם כללים כמו ב-`setup_network.bat`). **Preview changes** מציג מה ישתנה בלי לשנות. **Run setup** מריץ את חמשת השלבים ומציג כל שלב: מצב שני הצדדים, רשימת השינויים, חלון להעברת הכבלים ב-RF, ותוצאות הבדיקות. |
| **Test** | דף ה-iperf_web של ה-Jetson בתוך החלון, בעיצוב של האפליקציה ועל כל הגובה (התפריט מתקפל). שלבי Start server בתג אחד (לחיצה מציגה אותם), ופלט שרת ה-iperf3 במגירה שנפתחת בכפתור Server log. **Browser** פותח את הדף בחלון דפדפן רגיל. |
| **Jetson** | Deploy, Status, Rollback ו-Restart ל-iperf_web, ‏Setup SSH (נפתח בחלון משלו), וסיסמת ה-sudo. |
| **History** | הגדרות הרשת, בדיקות ה-iperf וסשני הווידאו, עם סינון לפי סוג והלוג המלא. **Export run (.txt)** שומר את ההרצה שנבחרה, ו-**Excel** שומר הכול בקובץ אחד (7 גיליונות: סיכום, הגדרות רשת, בדיקות ההגדרה, בדיקות iperf, כל מקטע של iperf, סשני וידאו, וכל שנייה של וידאו). חלון Save As נפתח בתיקיית ההורדות. |
| **Video** | ה-Jetson שולח קובץ וידאו למחשב, והחלון מציג את **המקור לצד מה שהתקבל** עם מדדים חיים. בוחרים קובץ מהתיקייה `video_stream\video_file_running`, קובעים איך לשלוח (כמו שהוא, או קידוד מחדש: codec, ‏bitrate, גודל תמונה; ב-Advanced גם fps, מרווח keyframe, ‏DSCP, פורט, jitter buffer ופעם אחת/לולאה), ולוחצים **Send**. מתעדכנים כל שנייה: Mb/s, פריימים, חבילות שאבדו ומחוץ לסדר, jitter, השהיה מקצה לקצה, הקפאות תמונה, ומה שה-Jetson מדווח (קצב, CPU, טמפרטורה), עם גרפים של 120 שניות. פירוט ב-[video_stream/README.md](video_stream/README.md#מסך-video-באפליקציה). |

- **בהיר/כהה ועברית/אנגלית:** שני הכפתורים בפס העליון משנים את כל האפליקציה, כולל דף הבדיקה. הבחירה נשמרת. בעברית הפלט של הסקריפטים נשאר באנגלית.
- **מסך מגע:** כל הכפתורים והשדות בגובה 44 פיקסלים לפחות, ואין פעולה שזמינה רק במעבר עכבר.
- **סיסמת sudo של ה-Jetson:** מבוקשת בפעם הראשונה שצריך אותה, ונשמרת בזיכרון בלבד עד שסוגרים את האפליקציה. היא לא נכתבת לדיסק או ללוג.
- **Start server מעדכן את iperf_web ב-Jetson:** הוא משווה את הקבצים (md5) לתיקייה הזו. אם הם שונים, הוא מתקין את הגרסה של התיקייה עם `deploy_jetson.ps1 -Restart` (גיבוי, בדיקת md5, הפעלה מחדש). לכן צריך את סיסמת ה-sudo, והאפליקציה מבקשת אותה אם היא עוד לא ידועה. אם העדכון נכשל, הבדיקה רצה עם הגרסה שב-Jetson. `start_server.bat` לא מעדכן (רק `-UpdateJetson`).
- **מה נשמר ל-History:**
  - **בדיקות iperf:** כל עוד האפליקציה פתוחה, היא עוקבת אחרי דף ה-iperf_web ושומרת כל בדיקה שהסתיימה ב-`%LOCALAPPDATA%\TrafficGenerator\history\` (200 האחרונות): הפרמטרים, כל מקטע, הסיכום, הלוג ופלט שרת ה-iperf3 במחשב. בדיקה שרצה כשהאפליקציה סגורה נשמרת רק אם הדף עדיין מציג אותה כשהאפליקציה נפתחת.
  - **סשני וידאו:** מסך Video ו-`pc_receiver.bat` כותבים כל סשן ל-`video_stream\windows\logs\pc_rx_<זמן>.csv`. ב-Jetson, ‏`jetson_receiver.bat` ו-`jetson_sender.bat` כותבים ל-`~/video_stream/logs/`, והאפליקציה מעתיקה משם ב-SSH. זה עובד אחרי Deploy אחד של video_stream; עד אז הם רצים כמו קודם, בלי קובץ.
- הלוג של האפליקציה: `%LOCALAPPDATA%\TrafficGenerator\app.log`.
- **למה סקריפט ולא EXE:** במחשבי החברה Defender חוסם קובצי EXE חדשים שלא נחתמו. `app\build.bat` עדיין בונה `TrafficGenerator.exe` (ב-`app\obj\`), לשימוש אם ה-IT יחתום עליו או יאשר אותו.
- בדיקות (רק לפיתוח, צריך Python): `python app\tests\test_app.py`.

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

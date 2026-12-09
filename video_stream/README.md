# הזרמת וידאו בין PC ל-Jetson, בשני הכיוונים, עם מדדים בזמן אמת

שני כיוונים, באותו פורמט (MPEG-TS בתוך RTP, פורט UDP 5004):

- **PC → Jetson:** סרטון מה-PC מפוענח במפענח החומרה של ה-Jetson ומוצג על המסך שלו.
- **Jetson → PC:** ה-Jetson שולח קובץ וידאו, מצלמת CSI, מצלמת USB או תבנית בדיקה. כשצריך, הוא מקודד במקודד החומרה שלו. ה-PC מציג את הווידאו בחלון.

בשני הכיוונים יש חלון מדדים שמתעדכן פעם בשנייה: כמה וידאו מגיע, כמה חבילות אבדו, כמה הגיעו לא בסדר, כמה פריימים בשנייה, ומה מצב המעבד והטמפרטורה ב-Jetson.

הכול מופעל מה-PC. ל-Jetson לא צריך להתחבר ידנית, אבל אפשר להפעיל את השולח גם ישירות ב-Jetson (ראה [הפעלה ישירות ב-Jetson](#הפעלה-ישירות-ב-jetson)).

```
 PC (Windows) 192.168.1.180                          Jetson 192.168.1.100
 ┌───────────────────────────────┐   כבל LAN   ┌──────────────────────────────────────┐
 │ כיוון 1: PC → Jetson          │             │                                      │
 │ stream_video.bat              │             │ video_rx.py                          │
 │   ffmpeg ── RTP/UDP:5004 ─────────────────────▶ סופר אובדן/סדר ─▶ GStreamer ─▶ מסך │
 │ jetson_receiver.bat           │             │   (rtpjitterbuffer + nvv4l2decoder)  │
 │   ◀── מדדים כל שנייה ── SSH ──────────────────── מדדים: NIC, CPU, טמפ'             │
 │                               │             │                                      │
 │ כיוון 2: Jetson → PC          │             │                                      │
 │ pc_receiver.bat               │             │ video_tx.py                          │
 │   pc_video_rx.py ◀── RTP/UDP:5004 ───────────── GStreamer: קובץ / מצלמה / תבנית   │
 │   סופר אובדן/סדר ─▶ ffplay    │             │   (nvv4l2h264enc כשמקודדים)          │
 │ jetson_sender.bat             │             │                                      │
 │   ◀── מדדים כל שנייה ── SSH ──────────────────── מדדים: קצב, fps, CPU, טמפ'         │
 └───────────────────────────────┘             └──────────────────────────────────────┘
```

| תיקייה | מה יש בה |
|---|---|
| `windows\` | `setup_ssh.bat` (הגדרה ראשונה)<br>כיוון 1: `jetson_receiver.bat` (מקבל ב-Jetson + מדדים), `stream_video.bat` (שולח מה-PC)<br>כיוון 2: `pc_receiver.bat` (מקבל ב-PC + חלון וידאו + מדדים), `jetson_sender.bat` (שולח מה-Jetson + מדדים) |
| `jetson/` | `video_rx.py` + `run_receiver.sh` (מקבל), `video_tx.py` + `run_sender.sh` (שולח). מועתקים ל-Jetson על ידי `setup_ssh.bat` או `deploy\deploy_jetson.bat` |

---

## הגדרה ראשונה (פעם אחת)

**דרישה מוקדמת:** הכבל והכתובות כבר מוגדרים עם `iperf_web\windows\setup_network.bat` ו-`setup_network.sh` (ראה `iperf_web\README.md`).

### צד PC
לוחצים פעמיים על **`windows\setup_ssh.bat`**. הסקריפט מוצא את ה-Jetson ב-`192.168.1.100`, ואם אין שם תשובה בכתובת הניהול `10.99.0.2` (למשל כשהפרופיל האחרון של ה-Jetson היה RF). אחר כך הוא:
1. מתקין **ffmpeg** עם winget, אם הוא עוד לא מותקן (בערך 200MB).
2. יוצר מפתח SSH ייעודי (`~\.ssh\id_jetson`) ומוסיף ל-`~\.ssh\config` את הכינוי `jetson`.
3. **מבקש את הסיסמה של ה-Jetson פעם אחת.** צריך להקליד אותה תוך 2 דקות, אחרת ה-Jetson סוגר את החיבור. התווים לא מופיעים בזמן ההקלדה, וזה תקין.
4. מעתיק את התיקייה `jetson/` ל-`~/video_stream` ב-Jetson.

מכאן והלאה `ssh jetson` עובד בלי סיסמה.

**לכיוון Jetson → PC צריך גם:**
- **Python 3** ב-PC (`winget install --id Python.Python.3.12 -e`). ‏`ffplay`, שמציג את הווידאו, מגיע עם ffmpeg.
- **כלל Firewall** שמאפשר UDP 5004 נכנס, אחרת Windows חוסם את הווידאו והמקבל מראה רק `NO INPUT`. ‏`iperf_web\windows\setup_network.bat` מוסיף אותו, וגם `pc_receiver.bat` מציע להוסיף אותו בהרצה הראשונה. בשתי הדרכים צריך לאשר הרשאות מנהל פעם אחת. שם הכלל: `video_stream UDP 5004`.

### צד Jetson
אין מה לעשות. GStreamer, מפענח החומרה, מקודד החומרה ו-python3-gi כבר כלולים ב-JetPack. כדי לראות וידאו על ה-Jetson צריך מסך מחובר ומשתמש `nvidia` מחובר לשולחן העבודה. כדי לשלוח ממצלמה, המצלמה צריכה להיות מחוברת.

> אחרי שינוי בקבצים שבתיקייה `jetson/`, מריצים שוב את `setup_ssh.bat` כדי להעתיק אותם מחדש.

---

## הרצה, כיוון 1: PC → Jetson

| # | איפה | מה עושים | מה רואים |
|---|---|---|---|
| 1 | PC | לוחצים פעמיים על **`jetson_receiver.bat`** | חלון עם שורת מדדים כל שנייה. בהתחלה מופיע `NO INPUT` |
| 2 | PC | לוחצים פעמיים על **`stream_video.bat`**, בוחרים סרטון ובוחרים מצב (1 או 2) | שורת ffmpeg מתעדכנת. אחרי שנייה או שתיים הסרטון מופיע על המסך של ה-Jetson |
| 3 | PC (אופציונלי) | עומס: `iperf_web\windows\start_server.bat`, ואז בדף `http://192.168.1.100:8080` בוחרים UDP עם **Reverse** | בחלון המקבל רואים איך העומס משפיע על הווידאו |
| 4 | PC | עוצרים: Ctrl+C בחלון השולח, ואז Ctrl+C בחלון המקבל | המקבל מדפיס **סיכום** של כל הבדיקה |

**שני מצבי שליחה:**
- **`1` / `copy`:** הסרטון נשלח כמו שהוא, בלי קידוד מחדש, והמעבד ב-PC כמעט לא עובד. ה-Keyframes נשארים כמו בקובץ. בסרטון הבדיקה יש Keyframe כל 6 שניות, ולכן אחרי אובדן התמונה מתאוששת לאט.
- **`2` / `gop1`:** קידוד מחדש ל-H.264 עם Keyframe כל שנייה, ב-800k. אחרי אובדן התמונה מתאוששת תוך שנייה. המחיר הוא עבודת מעבד ב-PC.

**הרצה משורת הפקודה** (מתוך התיקייה `windows`):
```powershell
.\stream_video.bat -Video "C:\path\video.mp4" -Mode gop1 -Bitrate 2M
```
```powershell
.\stream_video.bat -Video "C:\path\video.mp4" -Mode copy -Dscp 46
```
```powershell
.\jetson_receiver.bat -Codec h265
```
```powershell
.\jetson_receiver.bat -Sink fakesink
```
`-Codec h265` מתאים לסרטון H.265 במצב copy. ‏`-Sink fakesink` מתאים כשאין מסך ל-Jetson: הווידאו מפוענח והמדדים נספרים, אבל לא מוצגים.

---

## הרצה, כיוון 2: Jetson → PC

| # | איפה | מה עושים | מה רואים |
|---|---|---|---|
| 1 | PC | לוחצים פעמיים על **`pc_receiver.bat`** | חלון עם שורת מדדים כל שנייה, ובהתחלה `NO INPUT`. נפתח גם חלון וידאו ריק |
| 2 | PC | לוחצים פעמיים על **`jetson_sender.bat`** ובוחרים מקור (ראה למטה) | שורת מדדים של ה-Jetson כל שנייה. אחרי שנייה או שתיים הווידאו מופיע בחלון ב-PC |
| 3 | PC (אופציונלי) | עומס: `start_server.bat`, ואז בדף `http://192.168.1.100:8080` בוחרים UDP **בלי** Reverse (ה-Jetson שולח) | בחלון המקבל רואים איך העומס משפיע על הווידאו |
| 4 | PC | עוצרים: Ctrl+C בחלון השולח, ואז Ctrl+C בחלון המקבל | כל חלון מדפיס **סיכום**. מספר החבילות שנשלחו צריך להיות שווה למספר שהתקבלו |

**המקורות ש-`jetson_sender.bat` מציע:**
- **`1` קובץ מה-PC:** בוחרים קובץ, והוא מועתק ל-`~/video_stream/videos` ב-Jetson. בפעם הבאה, אם הקובץ כבר שם באותו גודל, הוא לא מועתק שוב. הקובץ מתנגן בלולאה, והזרם לא מתחיל מחדש בין סיבוב לסיבוב: מספרי הרצף ושעון הזרם ממשיכים.
- **`2` קובץ שכבר נמצא ב-Jetson:** בוחרים מספר מהרשימה של `~/video_stream/videos`, או מקלידים נתיב מלא.
- **`3` מצלמת CSI** (`nvarguscamerasrc`), ו-**`4` מצלמת USB** (`v4l2src`, בוחרים `/dev/videoN` מהרשימה): מקודדים במקודד החומרה, עם Keyframe כל שנייה.
- **`5` תבנית בדיקה:** פסי צבע עם שעון רץ. לא צריך קובץ או מצלמה, ועל השעון רואים מיד אם התמונה נתקעת.

לקובץ יש שני מצבים, כמו בכיוון 1:
- **`1` / `copy`:** שולחים את הקובץ כמו שהוא, H.264 או H.265, עם ה-Keyframes של הקובץ.
- **`2` / `encode`:** מפענחים ומקודדים מחדש במקודד החומרה של ה-Jetson, עם Keyframe כל שנייה. הקצב נקבע עם `-Bitrate` (ברירת המחדל: 4M).

**הרצה משורת הפקודה** (מתוך התיקייה `windows`):
```powershell
.\jetson_sender.bat -Source file -Video "C:\path\video.mp4" -Mode copy
```
```powershell
.\jetson_sender.bat -Source jetsonfile -JetsonFile "~/video_stream/videos/video.mp4" -Mode encode -Bitrate 2M
```
```powershell
.\jetson_sender.bat -Source csi -Size 1920x1080 -Fps 30 -Bitrate 8M
```
```powershell
.\jetson_sender.bat -Source usb -Device /dev/video0 -Size 640x480 -UsbFormat mjpeg
```
```powershell
.\jetson_sender.bat -Source test -Dscp 46
```
```powershell
.\pc_receiver.bat -NoVideo
```
`-UsbFormat mjpeg` מתאים למצלמות USB ששולחות רק MJPEG ברזולוציות גבוהות. ‏`-Once` מנגן קובץ פעם אחת בלי לולאה. ‏`-Codec h265` מקודד ל-H.265. ‏`-NoVideo` במקבל סופר בלי לפתוח חלון וידאו.

**אפשר להריץ את שני הכיוונים בו-זמנית:** כל צד מקבל בפורט 5004 שלו, ולכן אין התנגשות.

### הפעלה ישירות ב-Jetson
אפשר להפעיל את השולח גם מטרמינל ב-Jetson, בלי ה-PC:
```bash
~/video_stream/run_sender.sh --file ~/video_stream/videos/clip.mp4
~/video_stream/run_sender.sh --file clip.mp4 --mode encode --bitrate 2M
~/video_stream/run_sender.sh --source csi --width 1920 --height 1080 --fps 30
~/video_stream/run_sender.sh --source usb --device /dev/video0 --usb-format mjpeg
~/video_stream/run_sender.sh --source test --host 192.168.1.180
~/video_stream/run_sender.sh --help
```
כשמפעילים מ-SSH, הווידאו נשלח אוטומטית למחשב שממנו התחברו. אחרת הוא נשלח ל-`192.168.1.180`, ואפשר לשנות את הכתובת עם `--host`.

---

## מדדים בזמן אמת

### חלון המקבל (`jetson_receiver.bat`)
דוגמה מהבדיקה, עם התפרצות עומס של כ-390 Mbps באמצע:
```
time      in-Mbps  pkt/s  lost(+/total)   reorder(+/total)  fps   dec-drop  NIC-fifo(+/total)  sock-drop  UDP-bufErr+  eth-rx-Mbps  CPU   temp
23:03:43     0.30     28  +0/0            +3/76              15.2  0         +0/0               0          +0           0.3           32%  48.0C
23:03:44     0.96     90  +0/0            +0/76              18.8  0         +0/0               0          +137         273.3         39%  48.0C
23:03:45     0.24     23  +0/0            +0/76              16.0  0         +0/0               0          +17          389.5         36%  48.0C
```
בכל עמודת `+X/Y`, ‏`+X` הוא מה שקרה בשנייה האחרונה ו-`Y` הוא המצטבר מתחילת הבדיקה. ערך שהוא לא 0 מודגש בצבע.

| עמודה | מה היא מראה | ערך תקין | אם זה לא תקין |
|---|---|---|---|
| `in-Mbps` / `pkt/s` | וידאו שמגיע ל-Jetson | בערך הקצב של הסרטון. זה קופץ, כי פריים מלא גדול | `NO INPUT`: השולח לא רץ, או שהכבל או הכתובת שגויים |
| `lost` | חבילות RTP שלא הגיעו בכלל | **+0** | כל חבילה כזו היא חור בתמונה. בודקים את `NIC-fifo` |
| `reorder` | חבילות שהגיעו לא בסדר | קיים ב-PC הזה גם בלי עומס, כ-5% | לא פוגע בתמונה: ה-jitter buffer מסדר אותן מחדש. הסיכום מראה את העיכוב המקסימלי |
| `fps` | פריימים מפוענחים בשנייה | כמו בסרטון (בבדיקה: 16) | ירידה מתמשכת: מעבד עמוס, או שהווידאו לא מגיע |
| `dec-drop` | פריימים שהתצוגה זרקה | 0 | התצוגה לא עומדת בקצב |
| `NIC-fifo` | חבילות שכרטיס הרשת של ה-Jetson זרק **בחומרה** | +0 | עומס ממושך על ה-TX2. זו הסיבה העיקרית לאובדן (ראה ממצאים) |
| `sock-drop` | חבילות שנזרקו כי המקבל לא קרא מספיק מהר | 0 | ה-Jetson עמוס מדי |
| `UDP-bufErr+` | זריקות UDP ב-Jetson בכל התוכניות | 0 בלי עומס | תחת עומס מ-iperf3 זה צפוי, וזה לא נוגע לווידאו |
| `eth-rx-Mbps` | כל מה שמגיע בכבל: וידאו ועומס | בערך הווידאו, ובזמן עומס הווידאו ועוד iperf | מאשר שהעומס באמת מגיע |
| `CPU` / `temp` | עומס המעבד והטמפרטורה ב-Jetson | בבדיקה: 15–40%, ‏47–48°C | מעבד מעל 90% או טמפרטורה מעל 80°C עלולים לגרום לירידה ב-fps |

**הסיכום אחרי Ctrl+C**, מהבדיקה:
```
=== Summary (40 s) ===
Received RTP:      1675 packets, 2.2 MB
Lost:              0 (0.000%)
Out of order:      86 (max delay 8 ms; 0 arrived after the 200 ms jitter buffer)
Average fps:       16.3
NIC FIFO overflow: 0
UDP buffer errors: 786 (all sockets, including iperf3)
```

### חלון השולח (`stream_video.bat`)
```
frame=  263 fps= 17 q=-1.0 size=    1224KiB time=00:00:16.43 bitrate= 610.2kbits/s speed=1.04x
```
| שדה | ערך תקין |
|---|---|
| `fps` | כמו בסרטון |
| `bitrate` | הקצב שנשלח בפועל |
| `speed` | **בערך 1x**. ערך מתחת ל-1x אומר שה-PC לא עומד בקצב, בדרך כלל במצב gop1 עם Bitrate גבוה |

### חלון המקבל ב-PC (`pc_receiver.bat`)
דוגמה מבדיקה עם תבנית הבדיקה (‏1280x720@30, ‏4M):
```
time      in-Mbps  pkt/s  lost(+/total)   reorder(+/total)  fps   keyfr  video
11:20:44     3.96    373  +0/0            +0/0              30    1      on
```
| עמודה | מה היא מראה | ערך תקין |
|---|---|---|
| `in-Mbps` / `pkt/s` | וידאו שמגיע ל-PC | בערך הקצב שה-Jetson שולח (`out-Mbps` בחלון השולח). ‏`NO INPUT`: השולח לא רץ, או שה-Firewall חוסם |
| `lost` / `reorder` | כמו במקבל של ה-Jetson: חבילות שלא הגיעו / שהגיעו לא בסדר | `+0` |
| `fps` | פריימים שהגיעו בשנייה (נספרים בתוך ה-MPEG-TS) | כמו המקור |
| `keyfr` | Keyframes שהגיעו בשנייה | במצב encode, במצלמה ובתבנית: 1 |
| `video` | חלון הווידאו (ffplay) | `on`. ‏`closed`: החלון נסגר והספירה ממשיכה |

### חלון השולח ב-Jetson (`jetson_sender.bat`)
```
time      out-Mbps  pkt/s  fps    keyfr  loops  eth-tx-Mbps  tx-drop  CPU   temp
18:50:48      4.08    384  30     1      0      4.2          +0        35%  43.0C
```
| עמודה | מה היא מראה | ערך תקין |
|---|---|---|
| `out-Mbps` / `pkt/s` | הווידאו שה-Jetson שולח | `NOT SENDING`: המקור לא מייצר וידאו |
| `fps` / `keyfr` | פריימים / Keyframes שנשלחו בשנייה | כמו המקור. צהוב: פחות מ-80% מהקצב הצפוי |
| `loops` | כמה פעמים הקובץ התחיל מההתחלה | גדל בסוף כל סיבוב |
| `eth-tx-Mbps` | כל מה שה-Jetson שולח בכבל: וידאו, ועומס iperf אם יש | בערך `out-Mbps` כשאין עומס |
| `tx-drop` | חבילות שה-Jetson לא הצליח לשלוח | `+0` |
| `CPU` / `temp` | עומס המעבד והטמפרטורה ב-Jetson | בבדיקה: 25–40%, ‏42–44°C |

---

## ממצאים מהבדיקות (3/12/2026)
המערכת שנבדקה: ‏Jetson TX2 עם JetPack 4.4, ו-PC עם כרטיס Intel I219-LM, בחיבור כבל ישיר של 1 Gbps.

1. **חבילות מגיעות לא בסדר, גם בלי עומס.** בערך 5% מהחבילות, עם עיכוב של עד 8ms, ובלי אובדן. ב-MPEG-TS רגיל על UDP זה נראה למפענח כמו חבילה חסרה, והוא מייצר ריבועים בתמונה. **לכן הסקריפטים משתמשים ב-RTP:** יש בו מספר רצף לכל חבילה, ו-`rtpjitterbuffer` (‏200ms) מסדר את החבילות מחדש.
2. **אובדן אמיתי קורה בעומס ממושך.** בעומס UDP של כ-400 Mbps במשך 15 שניות, ה-FIFO של כרטיס הרשת ב-TX2 התמלא, והכרטיס זרק חבילות בחומרה, כולל חבילות וידאו. ההקלטה הראתה 68 חבילות וידאו חסרות מול 68 גלישות FIFO. בהתפרצויות קצרות של 3–4 שניות לא נמדד אובדן.
3. **התצוגה:** `nveglglessink` קורס (SIGSEGV) ב-JetPack 4.4, ולכן התצוגה היא `nvoverlaysink`: על כל המסך, מעל שולחן העבודה.
4. **iperf3 ב-Windows** (גרסה 3.1.3) לא שולח יותר מכ-410 Mbps, ולכן אי אפשר למלא איתו את הקו. בשילוב `-P` (כמה זרמים) עם `-R` שרת ה-iperf3 ב-PC נתקע, וצריך לסגור ולפתוח מחדש את `start_server.bat`.

---

## פתרון תקלות
| תסמין | מה עושים |
|---|---|
| `Could not connect to the Jetson` | בודקים `ping 192.168.1.100` (או `ping 10.99.0.2`) ומריצים שוב `setup_ssh.bat` |
| SSH מבקש סיסמה כל פעם | מריצים שוב `setup_ssh.bat`. בחלונות האלה צריך להשתמש בכינוי `jetson`, לא ב-`nvidia@...` |
| המקבל מראה `NO INPUT` כל הזמן | האם השולח רץ? האם הכתובת היא `192.168.1.100` והפורט `5004`? |
| `Cannot listen on UDP port 5004` | מקבל קודם עדיין רץ. מריצים `ssh jetson "pkill -f video_rx; pkill gst-launch-1.0"` |
| הסרטון לא מופיע על המסך, אבל `fps` מתעדכן | המסך כבוי או לא מחובר. אפשר לעבוד עם `-Sink fakesink` |
| `not-negotiated` או `fps` נשאר `-` | הקודק לא מתאים. ‏H.265 צריך `-Codec h265`, או לשלוח במצב `gop1` |
| `speed` מתחת ל-1x בשולח | מורידים את `-Bitrate` או עוברים למצב `copy` |
| הקובץ `iperf3.exe` לא מגיב (`unable to read from stream socket`) | סוגרים את `start_server.bat` ופותחים אותו מחדש |
| `pc_receiver.bat` מראה `NO INPUT` כל הזמן, והשולח מראה שהוא שולח | ה-Firewall חוסם. מריצים שוב את `pc_receiver.bat` ומאשרים את הוספת הכלל, או מריצים `setup_network.bat` |
| `Cannot listen on UDP port 5004` ב-PC | מקבל אחר כבר רץ ב-PC. סוגרים את החלון שלו |
| `video_tx.py is missing` | מריצים `setup_ssh.bat` או `deploy\deploy_jetson.bat -Tool video_stream` |
| `Nothing was sent ... No cameras available` | מצלמת ה-CSI לא מחוברת או לא מזוהה |
| מצלמת USB: `not-negotiated`, או `Nothing was sent` | המצלמה לא תומכת ברזולוציה או בקצב שנבחרו. מנסים `-UsbFormat mjpeg` או `-Size 640x480` |
| חלון הווידאו ב-PC פתוח אבל שחור | מחכים ל-Keyframe הבא: בעד שנייה במצבים encode, מצלמה ותבנית, ובמצב copy לפי הקובץ |

---

## פקודות ידניות (בלי הסקריפטים)
**Jetson, המקבל:**
```bash
gst-launch-1.0 udpsrc port=5004 caps="application/x-rtp, media=video, clock-rate=90000, encoding-name=MP2T, payload=33" ! rtpjitterbuffer latency=200 ! rtpmp2tdepay ! tsdemux ! h264parse ! nvv4l2decoder ! nvoverlaysink sync=false
```
**PC, השולח:**
```powershell
ffmpeg -re -stream_loop -1 -i "C:\path\video.mp4" -an -c copy -f rtp_mpegts "rtp://192.168.1.100:5004?pkt_size=1328"
```
**Jetson, שולח תבנית בדיקה ל-PC:**
```bash
gst-launch-1.0 videotestsrc is-live=true ! video/x-raw,width=1280,height=720,framerate=30/1,format=I420 ! nvvidconv ! "video/x-raw(memory:NVMM),format=I420" ! nvv4l2h264enc bitrate=4000000 iframeinterval=30 insert-sps-pps=true ! h264parse config-interval=-1 ! mpegtsmux alignment=7 ! rtpmp2tpay pt=33 mtu=1328 ! udpsink host=192.168.1.180 port=5004
```
**PC, מקבל ומציג:**
```powershell
ffplay -fflags nobuffer -flags low_delay rtp://0.0.0.0:5004
```

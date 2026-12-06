# Traffic Generator – Jetson TX2 ↔ Windows

כלים לבדיקת רשת בין מחשב Windows ל-Jetson TX2 שמחוברים בכבל LAN ישיר
(PC `192.168.1.180`, Jetson `192.168.1.100`).

| תיקייה | מה זה | מדריך |
|---|---|---|
| [`iperf_web/`](iperf_web/) | בדיקות iperf3 (TCP/UDP, DSCP, רוחב פס) מממשק web שרץ על ה-Jetson | [iperf_web/README.md](iperf_web/README.md) |
| [`video_stream/`](video_stream/) | הזרמת וידאו PC → Jetson ב-RTP עם מדדי אובדן וסדר בזמן אמת | [video_stream/README.md](video_stream/README.md) |

בכל תיקייה יש `windows\` (מה שרץ על ה-PC) ו-`jetson/` (מה שמועתק ל-Jetson).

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

## רישיונות של רכיבים חיצוניים

`iperf3.exe` ו-`cygwin1.dll` מגיעים מפרויקטים חיצוניים. פרטים ב-[`THIRD_PARTY.md`](THIRD_PARTY.md).

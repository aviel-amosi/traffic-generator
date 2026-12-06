# Changelog

כל שינוי בגרסה מתועד כאן. מספור הגרסאות: `MAJOR.MINOR.PATCH`, גרסה אחת לכל הריפו.

## [1.1.0] - 2026-12-06

### deploy (חדש)
- `deploy\deploy_jetson.bat`: מעתיק את `iperf_web/jetson` ו-`video_stream/jetson` ל-Jetson ב-SSH.
  שומר גיבוי של הגרסה הקודמת, בודק md5 לכל קובץ, ורושם ב-Jetson איזו גרסה ואיזה commit הותקנו.
- מצבים: `-Status` (השוואה בלי שינוי), `-Rollback` (חזרה לגיבוי האחרון), `-Restart` (הפעלה מחדש של iperf_web), `-Tool`, `-Force`.

### iperf_web – תיקונים
- **TCP הפוך (`-R`):** הכרטיס TCP retransmits הציג `0`, למרות שבמצב הזה ל-Jetson אין נתוני retransmits (ה-PC הוא השולח). עכשיו מוצג `—`.
- **UDP כשה-Jetson שולח:** בסוף הבדיקה הכרטיסים Packet loss ו-Jitter נשארו `—`, למרות שהאובדן מה-PC הופיע בשורת הסיכום. עכשיו הם מתמלאים מהסיכום. בזמן הבדיקה עדיין מוצג `—`, כי רק המקבל יודע מה אבד.

## [1.0.0] - 2026-12-06

הגרסה הראשונה בגיט. זהה למה שרץ כרגע על ה-Jetson.

### iperf_web
- שרת web על ה-Jetson (פורט 8080) שמריץ בדיקות iperf3 מול מחשב Windows, עם גרפים ומדדים חיים בדפדפן.
- סקריפטים להגדרת הרשת בשני הצדדים (`setup_network.bat` / `setup_network.sh`) ולהפעלה אוטומטית ב-Jetson (`install_autostart.sh`).
- `start_server.bat` עם `iperf3.exe` 3.1.3 לצד ה-Windows.

### video_stream
- הזרמת וידאו PC → Jetson ב-RTP (ffmpeg), פענוח חומרה ב-Jetson והצגה על המסך שלו.
- חלון מדדים ב-PC (דרך SSH): קצב, אובדן חבילות, חבילות שהגיעו לא בסדר, FPS, מצב כרטיס הרשת, CPU וטמפרטורה.
- `setup_ssh.bat` להגדרה ראשונה: ffmpeg, SSH בלי סיסמה, והעתקת הסקריפטים ל-Jetson.

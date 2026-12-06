# Changelog

כל שינוי בגרסה מתועד כאן. מספור הגרסאות: `MAJOR.MINOR.PATCH`, גרסה אחת לכל הריפו.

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

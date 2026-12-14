"use strict";
// Hebrew for the window. The English text in the code is the key; a missing key shows the English text.
// Lines that come from the scripts (the consoles) stay in English, as the scripts print them.

const HE_ON = document.documentElement.lang === "he";

const HE = {
  // rail and titles
  "Dashboard": "לוח בקרה", "Network": "רשת", "Test": "בדיקה", "Jetson": "Jetson", "History": "היסטוריה", "Video": "וידאו",
  "next": "בקרוב", "Fold the menu": "קיפול התפריט", "Open the menu": "פתיחת התפריט",
  "PC and Jetson at a glance": "המחשב וה-Jetson במבט אחד",
  "Choose a profile, check its values, and set both sides": "בחירת פרופיל, בדיקת הערכים והגדרת שני הצדדים",
  "iperf3 between this PC and the Jetson": "iperf3 בין המחשב הזה ל-Jetson",
  "Deploy, sudo and SSH": "פריסה, sudo ו-SSH",
  "Every network setup run, with its log": "כל הרצה של הגדרת רשת, עם הלוג שלה",
  "Next phase": "השלב הבא",
  "Light / dark": "בהיר / כהה", "Light background": "רקע בהיר", "Dark background": "רקע כהה",

  // dashboard: topology
  "answers": "עונה", "no answer": "אין תשובה", "no ping": "אין תשובה לפינג", "not checked": "לא נבדק",
  "network setup running": "הגדרת רשת רצה",
  "no answer to ping (a modem may ignore it)": "אין תשובה לפינג (מודם עשוי להתעלם ממנו)",
  "Direct cable": "כבל ישיר", "management": "ניהול", "iperf_web page answers": "דף iperf_web עונה",
  "radio": "רדיו", "the Jetson answers": "ה-Jetson עונה", "ground modem": "מודם קרקע", "air modem": "מודם אוויר",
  "radio · LAN {0}": "רדיו · LAN {0}", "Radio link": "קישור רדיו",
  "PC → GDT ≈ radio ≈ ADT → Jetson · the PC reaches the Jetson at {0}": "מחשב ← GDT ≈ רדיו ≈ ADT ← Jetson · המחשב מגיע ל-Jetson בכתובת {0}",
  "PC and Jetson on one cable · management {0}": "המחשב וה-Jetson על כבל אחד · ניהול {0}",
  "Active profile": "פרופיל פעיל", "Setup running": "הגדרה רצה",

  // dashboard: live strip
  "Traffic now": "תעבורה עכשיו", "Latency": "השהיה", "Adapter": "מתאם",
  "scale {0} Mb/s": "סקאלה {0} Mb/s", "ping · management": "פינג · ניהול",
  "PC → GDT": "מחשב ← GDT", "PC → Jetson": "מחשב ← Jetson",
  "paused while the network setup runs": "מושהה בזמן שהגדרת הרשת רצה",
  "link": "קישור", "{0}% of the link in use": "{0}% מהקישור בשימוש",
  "No adapter with the profile's PC address": "אין מתאם עם כתובת המחשב של הפרופיל",

  // dashboard: cards and tiles
  "Setup network": "הגדרת רשת", "Connect, exchange, decide, apply, verify": "חיבור, החלפת מידע, החלטה, החלה, אימות",
  "Preview": "תצוגה מקדימה", "Start server": "הפעלת שרת", "Open test": "פתיחת הבדיקה",
  "iperf_web on the Jetson, iperf3 server on this PC": "iperf_web ב-Jetson, שרת iperf3 במחשב הזה",
  "Starts iperf_web on the Jetson if needed, sets the page's Server IP for the profile, opens the page on the Jetson's screen, and starts the iperf3 server here.":
    "מפעיל את iperf_web ב-Jetson אם צריך, קובע את Server IP של הדף לפי הפרופיל, פותח את הדף במסך של ה-Jetson ומפעיל כאן את שרת iperf3.",
  "RF: sets the radio addresses on both sides over the direct cable, then asks you to move the cables to the modems and runs the four link checks.":
    "RF: קובע את כתובות הרדיו בשני הצדדים דרך הכבל הישיר, מבקש להעביר את הכבלים למודמים ומריץ את ארבע בדיקות הקישור.",
  "LAN: sets the direct-cable addresses on both sides, removes leftovers of other profiles, and verifies the path both ways.":
    "LAN: קובע את כתובות הכבל הישיר בשני הצדדים, מסיר שאריות של פרופילים אחרים ומאמת את המסלול בשני הכיוונים.",
  "running...": "רץ...", "starting...": "מופעל...", "server is running": "השרת רץ",
  "No setup yet": "עוד אין הגדרה", ":{0} used by another program": ":{0} תפוס על ידי תוכנה אחרת", "iperf3 stopped": "iperf3 עצור",
  "Last setup": "הגדרה אחרונה", "None yet": "עוד אין", "Run Setup network": "הריצו הגדרת רשת",
  "Jetson page": "הדף ב-Jetson", "Answers": "עונה", "Not answering": "לא עונה", "iperf_web at {0}": "iperf_web בכתובת {0}",
  "iperf3 server": "שרת iperf3", "Listening": "מאזין", "Port in use": "הפורט תפוס", "Stopped": "עצור",
  "port {0} · since {1}": "פורט {0} · מאז {1}", "another program holds {0}": "תוכנה אחרת מחזיקה את {0}", "Start server starts it": "הפעלת שרת מפעילה אותו",
  "Management link": "קישור ניהול", "Off": "כבוי", "No answer": "אין תשובה",
  "direct cable still connected": "הכבל הישיר עדיין מחובר", "expected: the cables are on the modems": "צפוי: הכבלים על המודמים",

  // rail status
  "iperf3 server listening": "שרת iperf3 מאזין", "iperf3 server stopped": "שרת iperf3 עצור", "iperf3 server listening :{0}": "שרת iperf3 מאזין :{0}",
  "sudo password kept for this session": "סיסמת sudo שמורה לחלון הזה", "sudo password not set": "סיסמת sudo לא הוזנה",
  "connected to the app": "מחובר לאפליקציה", "reconnecting...": "מתחבר מחדש...",
  "Kept for this session.": "שמורה לחלון הזה.", "Not set: you will be asked when it is needed.": "לא הוזנה: תתבקשו כשיהיה בה צורך.",
  "listening on {0}": "מאזין על {0}", "stopped": "עצור",

  // jobs (titles from the app)
  "Network setup": "הגדרת רשת",

  // network page
  "PC IP / mask": "IP / מסכה של המחשב", "PC gateway (GDT)": "שער המחשב (GDT)", "Jetson IP / mask": "IP / מסכה של ה-Jetson",
  "Jetson gateway (ADT)": "שער ה-Jetson (ADT)", "Jetson from the PC": "ה-Jetson מהמחשב",
  "active": "פעיל", "not confirmed": "לא מאושר", "Edit values": "עריכת ערכים",
  "Direct cable PC <-> Jetson": "כבל ישיר: מחשב ↔ Jetson", "PC -> GDT ~~ radio ~~ ADT -> Jetson": "מחשב ← GDT ≈ רדיו ≈ ADT ← Jetson",
  "Values are saved in network_profiles.json. The routes are computed: the GDT is the PC's default gateway, and the Jetson reaches the PC's subnet through the ADT.":
    "הערכים נשמרים ב-network_profiles.json. הנתיבים מחושבים: ה-GDT הוא שער ברירת המחדל של המחשב, וה-Jetson מגיע לרשת של המחשב דרך ה-ADT.",
  "Preview changes": "תצוגה מקדימה של השינויים", "Run setup": "הרצת הגדרה", "Cancel": "ביטול", "Full output": "הפלט המלא",
  "Connect": "חיבור", "Exchange": "החלפת מידע", "Decide": "החלטה", "Apply": "החלה", "Verify": "אימות",
  "none": "אין", "PC": "מחשב", "JETSON": "JETSON", "PC NOW": "המחשב עכשיו", "JETSON NOW": "ה-JETSON עכשיו",
  "Addresses": "כתובות", "Routes": "נתיבים", "Profile now": "פרופיל נוכחי", "Interface": "ממשק", "Installed": "מותקן", "Clock": "שעון", "Matches": "תואם",
  "yes": "כן", "no": "לא",
  "Ready to set {0}": "מוכן להגדיר {0}",
  "Preview shows what would change, without changing anything. Run sets both sides and verifies.":
    "תצוגה מקדימה מראה מה ישתנה, בלי לשנות דבר. הרצה מגדירה את שני הצדדים ומאמתת.",
  "Last run": "הרצה אחרונה", "running": "רץ", "finished": "הסתיים", "stopped · exit {0}": "נעצר · קוד יציאה {0}",
  "Jetson at {0}": "ה-Jetson בכתובת {0}", "management address": "כתובת ניהול",
  "LAN address - the management address is added in this run": "כתובת LAN - כתובת הניהול תתווסף בהרצה הזו",
  "PC adapter": "מתאם המחשב", "off by {0} s - set in Apply": "סטייה של {0} ש' - נקבע בשלב ההחלה",
  "Last run: {0}, {1}, verify {2}": "הרצה אחרונה: {0}, {1}, אימות {2}",
  "address {0}  (leftover)": "כתובת {0}  (שארית)", "route {0}  (leftover)": "נתיב {0}  (שארית)", "address {0}": "כתובת {0}", "route {0}": "נתיב {0}",
  "ADD": "הוספה", "REMOVE": "הסרה", "No change needed on either side": "אין צורך בשינוי באף צד",
  "Confirm the Windows administrator prompt (UAC) for this PC's addresses and firewall.": "אשרו את חלון המנהל של Windows (UAC) עבור הכתובות וחומת האש של המחשב.",
  "Saved in last_run.json": "נשמר ב-last_run.json", "Open the log": "פתיחת הלוג", "PREVIEW": "תצוגה מקדימה",
  "Nothing was changed. Run the setup to apply these changes.": "שום דבר לא השתנה. הריצו את ההגדרה כדי להחיל את השינויים.",
  "STOPPED": "נעצר", "The run did not finish. The details are in the output below.": "ההרצה לא הסתיימה. הפרטים בפלט למטה.", "Show output": "הצגת הפלט",
  "The Jetson did not accept the sudo password. Type it again on the next run.": "ה-Jetson לא קיבל את סיסמת ה-sudo. הקלידו אותה שוב בהרצה הבאה.",
  "Network setup changes the Jetson's addresses as root. Type the Jetson's sudo password.": "הגדרת הרשת משנה את הכתובות של ה-Jetson כ-root. הקלידו את סיסמת ה-sudo של ה-Jetson.",
  "Cancel the run?": "לבטל את ההרצה?",
  "The setup is in the Apply step. Stopping now can leave the PC or the Jetson half set: run the setup again afterwards, over the direct cable.":
    "ההגדרה בשלב ההחלה. עצירה עכשיו עלולה להשאיר את המחשב או את ה-Jetson מוגדרים בחצי: הריצו את ההגדרה שוב אחר כך, דרך הכבל הישיר.",
  "Nothing has been changed yet in this run.": "בהרצה הזו עוד לא שונה דבר.",
  "Cancel the run": "ביטול ההרצה", "Keep running": "להמשיך",

  // modals
  "Jetson sudo password": "סיסמת sudo של ה-Jetson", "password": "סיסמה", "Kept in memory only while the app is open.": "נשמרת בזיכרון בלבד, כל עוד האפליקציה פתוחה.",
  "Continue": "המשך", "A question from the setup": "שאלה מההגדרה", "No": "לא", "Yes": "כן",
  "Move the cables to the modems": "העבירו את הכבלים למודמים",
  "Both sides are set. Connect the PC to the ground modem and the Jetson to the air modem, then continue to the four link checks.":
    "שני הצדדים מוגדרים. חברו את המחשב למודם הקרקע ואת ה-Jetson למודם האוויר, ואז המשיכו לארבע בדיקות הקישור.",
  "Cables connected": "הכבלים מחוברים", "Keep it for this session": "לשמור לחלון הזה", "Answer": "תשובה",
  "IP address": "כתובת IP", "Mask": "מסכה", "24 or 255.255.255.0": "24 או 255.255.255.0", "Gateway (GDT)": "שער (GDT)", "Gateway (ADT)": "שער (ADT)",
  "the PC's default gateway": "שער ברירת המחדל של המחשב", "the Jetson's route to the PC's subnet": "הנתיב של ה-Jetson לרשת של המחשב",
  "the ADT's radio address; empty for none": "כתובת הרדיו של ה-ADT; ריק אם אין", "Edit {0} values": "עריכת ערכי {0}",
  "Close": "סגירה", "Save": "שמירה", "{0} values saved": "ערכי {0} נשמרו",

  // test page
  "Restart iperf3": "הפעלה מחדש של iperf3", "Stop iperf3": "עצירת iperf3", "Reload": "רענון", "Browser": "דפדפן", "Server log": "לוג השרת",
  "Restart the iperf3 server on this PC": "הפעלה מחדש של שרת iperf3 במחשב הזה", "Reload the page": "טעינה מחדש של הדף",
  "Open in the browser": "פתיחה בדפדפן", "Show / hide the iperf3 server output": "הצגה / הסתרה של הפלט של שרת iperf3",
  "The test page is not open yet": "דף הבדיקה עוד לא פתוח", "Start the server: the Jetson's iperf_web page opens here.": "הפעילו את השרת: דף iperf_web של ה-Jetson ייפתח כאן.",
  "The page address is not known yet.": "כתובת הדף עוד לא ידועה.",
  "Find Jetson": "איתור Jetson", "iperf_web": "iperf_web", "Server IP": "Server IP", "Jetson browser": "דפדפן ה-Jetson",
  "Starting · {0}": "מפעיל · {0}", "{0} failed": "{0} נכשל", "iperf3 :{0} · with warnings": "iperf3 :{0} · עם אזהרות",
  "Ready · iperf3 :{0}": "מוכן · iperf3 :{0}", "Server not started": "השרת לא הופעל", "The start steps": "שלבי ההפעלה",

  // jetson page
  "Deploy": "פריסה", "Copies the Jetson parts (iperf_web, video_stream) to the Jetson, backs up the old version and checks every file.":
    "מעתיק את החלקים של ה-Jetson (iperf_web, video_stream) ל-Jetson, מגבה את הגרסה הקודמת ובודק כל קובץ.",
  "Status": "מצב", "Force": "בכוח", "Rollback": "חזרה לגרסה קודמת", "Restart iperf_web": "הפעלה מחדש של iperf_web", "ALL": "הכל",
  "The output of Status, Deploy, Rollback and Restart appears here.": "הפלט של מצב, פריסה, חזרה והפעלה מחדש מופיע כאן.",
  "Sudo password": "סיסמת sudo",
  "Needed to change the Jetson's network and to restart iperf_web. Kept in memory only while the app is open, never saved.":
    "נחוצה כדי לשנות את הרשת של ה-Jetson ולהפעיל מחדש את iperf_web. נשמרת בזיכרון בלבד כל עוד האפליקציה פתוחה, ולעולם לא נכתבת לדיסק.",
  "Jetson password": "סיסמת ה-Jetson", "Keep": "שמירה", "Forget": "שכחה", "one time per PC": "פעם אחת לכל מחשב",
  "Creates the key and the \"jetson\" alias, so no password is needed afterwards. It opens its own window: type the Jetson's login password there once. It also installs ffmpeg and copies the video scripts.":
    "יוצר את המפתח ואת הכינוי \"jetson\", כך שלא צריך סיסמה אחר כך. נפתח בחלון משלו: הקלידו שם פעם אחת את סיסמת הכניסה של ה-Jetson. הוא גם מתקין ffmpeg ומעתיק את סקריפטי הווידאו.",
  "Setup SSH": "הגדרת SSH", "Folders": "תיקיות", "Project folder": "תיקיית הפרויקט", "Setup logs": "לוגים של ההגדרה",
  "Restarting iperf_web needs root on the Jetson.": "הפעלה מחדש של iperf_web דורשת root ב-Jetson.",
  "Type the password first.": "הקלידו קודם את הסיסמה.", "Kept for this session": "נשמרה לחלון הזה", "Forgotten": "נשכחה",
  "Setup SSH opened in its own window": "הגדרת SSH נפתחה בחלון משלה",
  "The Jetson did not accept the sudo password.": "ה-Jetson לא קיבל את סיסמת ה-sudo.",

  // history and video
  "Runs": "הרצות", "Log": "לוג", "Choose a run.": "בחרו הרצה.", "Refresh": "רענון", "No runs yet.": "עוד אין הרצות.",
  "Video streaming": "הזרמת וידאו", "The next phase: both directions, with their parameters and live metrics, here in the app.":
    "השלב הבא: שני הכיוונים, עם הפרמטרים והמדדים החיים שלהם, כאן באפליקציה.",
  "Parameters before sending": "פרמטרים לפני שליחה",
  "Source, mode, codec, bitrate, size, fps, GOP, DSCP, for PC → Jetson and Jetson → PC.": "מקור, מצב, קודק, קצב, גודל, fps, GOP, DSCP, עבור מחשב ← Jetson ו-Jetson ← מחשב.",
  "Live metrics": "מדדים חיים", "In-Mbps, lost, reorder, fps, keyframes, CPU and temperature, as tiles and charts.": "Mbps נכנס, אובדן, סדר שגוי, fps, פריימי מפתח, CPU וטמפרטורה, כאריחים וגרפים.",
  "During an iperf test": "במהלך בדיקת iperf", "The video panel next to the test page, to see how load affects the picture.": "חלון הווידאו ליד דף הבדיקה, כדי לראות איך העומס משפיע על התמונה.",
  // round 3: iperf_web update, History with iperf and video, export
  "Update iperf_web": "עדכון iperf_web", "iperf_web on the Jetson was updated to this folder's version.": "iperf_web ב-Jetson עודכן לגרסה שבתיקייה הזו.", "iperf_web on the Jetson was not updated: {0}. The test runs with its version.": "iperf_web ב-Jetson לא עודכן: {0}. הבדיקה רצה עם הגרסה שלו.",
  "no SSH": "אין SSH", "no sudo password": "אין סיסמת sudo", "Opened in the browser": "נפתח בדפדפן",
  "Network setups, iperf tests and video sessions, with their logs": "הגדרות רשת, בדיקות iperf וסשנים של וידאו, עם הלוגים שלהם", "All": "הכול", "iperf": "iperf",
  "Excel": "Excel", "Export run (.txt)": "ייצוא הרצה כקובץ טקסט", "Everything in one Excel file: network setups, iperf tests, video sessions": "הכול בקובץ Excel אחד: הגדרות רשת, בדיקות iperf, סשנים של וידאו",
  "avg {0} Mb/s": "ממוצע {0} Mb/s", "loss {0}%": "אובדן {0}%", "retr {0}": "שידורים חוזרים {0}",
  "lost {0}": "אבדו {0}", "{0} s": "{0} ש׳", "video": "וידאו",
  "Saving…": "שומר…", "Saved: {0}": "נשמר: {0}", "Open": "פתיחה",
  "Open folder": "פתיחת התיקייה", "the Jetson did not answer": "ה-Jetson לא ענה", "Summary": "סיכום",
  "Time": "זמן", "Kind": "סוג", "Profile": "פרופיל",
  "Result": "תוצאה", "Details": "פרטים", "File": "קובץ",
  "Network setups": "הגדרות רשת", "PC addresses": "כתובות המחשב", "Jetson addresses": "כתובות ה-Jetson",
  "Checks": "בדיקות", "Setup time": "זמן ההגדרה", "Check": "בדיקה",
  "Detail": "פירוט", "iperf tests": "בדיקות iperf", "Start": "התחלה",
  "End": "סיום", "Protocol": "פרוטוקול", "Direction": "כיוון",
  "Bitrate (-b)": "קצב (-b)", "Duration (-t)": "משך (-t)", "Streams (-P)": "זרמים (-P)",
  "Average Mb/s": "ממוצע Mb/s", "Min Mb/s": "מינימום Mb/s", "Max Mb/s": "מקסימום Mb/s",
  "Loss %": "אובדן %", "Lost": "אבדו", "Total": "סה״כ",
  "Jitter ms": "ג׳יטר ms", "Retransmits": "שידורים חוזרים", "Intervals": "מקטעים",
  "Final": "שורת סיכום", "Command": "פקודה", "iperf intervals": "מקטעי iperf",
  "Test start": "תחילת הבדיקה", "Start s": "התחלה (ש׳)", "End s": "סיום (ש׳)",
  "Mb/s": "Mb/s", "Video sessions": "סשנים של וידאו", "Side": "צד",
  "Seconds": "שניות", "Average fps": "fps ממוצע", "Lost %": "אבדו %",
  "Out of order": "לא בסדר", "Keyframes": "פריימי מפתח", "Frames": "פריימים",
  "Average CPU %": "CPU ממוצע %", "Max temperature °C": "טמפרטורה מרבית °C", "Finished": "הסתיים",
  "Video seconds": "וידאו לפי שנייה", "Session start": "תחילת הסשן", "In Mb/s": "נכנס Mb/s",
  "Out Mb/s": "יוצא Mb/s", "Packets/s": "חבילות/ש׳", "fps": "fps",
  "Decoder drops": "השמטות מפענח", "NIC FIFO drops": "השמטות FIFO בכרטיס", "Socket drops": "השמטות socket",
  "UDP buffer errors": "שגיאות חוצץ UDP", "Ethernet in Mb/s": "Ethernet נכנס Mb/s", "Ethernet out Mb/s": "Ethernet יוצא Mb/s",
  "Send drops": "השמטות שליחה", "File loops": "סבבי קובץ", "CPU %": "CPU %",
  "Temperature °C": "טמפרטורה °C", "Video window": "חלון הווידאו", "iperf test": "בדיקת iperf",
  "Video session": "סשן וידאו", "Jetson = server": "Jetson = שרת", "PC to Jetson": "מהמחשב ל-Jetson", "Jetson to PC": "מה-Jetson למחשב",
  "average": "ממוצע", "loss": "אובדן", "done": "הסתיים",
  "interrupted": "נקטע", "not finished": "לא הסתיים", "lost": "אבדו",
  "PC receives": "המחשב מקבל", "Jetson receives": "ה-Jetson מקבל", "Jetson sends": "ה-Jetson שולח",
  "Note": "הערה", "The Jetson's video sessions are missing": "הסשנים של ה-Jetson חסרים",
  "Frames shown": "פריימים שהוצגו", "Network delay ms": "השהיית רשת ms", "End-to-end delay ms": "השהיה מקצה לקצה ms",
  "Max end-to-end delay ms": "השהיה מקצה לקצה מקסימלית ms", "Freezes": "הקפאות", "Freeze ms": "משך הקפאה ms",
  "Decode errors": "שגיאות פענוח", "Average jitter ms": "Jitter ממוצע ms", "Average end-to-end delay ms": "השהיה מקצה לקצה ממוצעת ms",
  "Video file": "קובץ וידאו", "Sent as": "נשלח כ",

  // video page
  "The Jetson sends a file to this PC: the original next to what arrived, with live metrics": "ה-Jetson שולח קובץ למחשב הזה: המקור לצד מה שהתקבל, עם מדדים חיים",
  "Source and parameters": "מקור ופרמטרים", "Jetson → PC": "Jetson ← מחשב",
  "Read the folder again": "קריאה מחדש של התיקייה", "Open the videos folder": "פתיחת תיקיית הסרטונים",
  "Mode": "מצב", "As is": "כמו שהוא", "Re-encode": "קידוד מחדש",
  "The file's own video, untouched": "הווידאו של הקובץ עצמו, בלי שינוי",
  "The Jetson decodes the file and encodes it again with these values": "ה-Jetson מפענח את הקובץ ומקודד אותו מחדש עם הערכים האלה",
  "Codec": "Codec", "Bitrate": "Bitrate", "Picture size": "גודל תמונה", "Advanced": "מתקדם",
  "Frames per second": "פריימים בשנייה", "Keyframe every (s)": "Keyframe כל (שניות)", "DSCP": "DSCP",
  "0–63, empty: not marked": "0–63, ריק: בלי סימון", "UDP port": "פורט UDP", "Jitter buffer (ms)": "Jitter buffer ‏(ms)",
  "Waits this long for packets out of order": "ממתין כך לחבילות שהגיעו מחוץ לסדר",
  "Repeat": "חזרה", "Loop": "לולאה", "Once": "פעם אחת", "Send": "שלח", "Stop": "עצור",
  "Original": "מקורי", "The file, played on this PC": "הקובץ, מנוגן במחשב הזה",
  "Received": "התקבל", "As it arrived from the Jetson": "כפי שהגיע מה-Jetson",
  "PC in": "נכנס למחשב", "Jetson out": "יוצא מה-Jetson", "Packets": "חבילות",
  "End-to-end delay": "השהיה מקצה לקצה", "Average": "ממוצע", "Max": "מקסימום", "Jitter": "Jitter", "Sender output": "פלט השולח",
  "No video files in the folder": "אין קובצי וידאו בתיקייה", "As in the file": "כמו בקובץ",
  "Choose a video file from the folder.": "צריך לבחור קובץ וידאו מהתיקייה.",
  "50k to 100M, for example 2M": "בין 50k ל-100M, לדוגמה 2M", "0.1 to 30 seconds": "בין 0.1 ל-30 שניות",
  "0 to 63, or empty": "בין 0 ל-63, או ריק", "1024 to 65535": "בין 1024 ל-65535", "0 to 3000 ms": "בין 0 ל-3000 ms",
  "Put a video file in the folder, then read it again.": "שימו קובץ וידאו בתיקייה, ואז קראו אותה מחדש.",
  "This window cannot play this kind of file. The received picture is still shown.": "החלון הזה לא יכול לנגן קובץ מהסוג הזה. התמונה שהתקבלה עדיין מוצגת.",
  "The decoder stopped. The counters continue without a picture.": "המפענח נעצר. הספירה ממשיכה בלי תמונה.",
  "Waiting for the first picture…": "ממתין לתמונה הראשונה…",
  "The received video appears here after Send.": "הווידאו שהתקבל יופיע כאן אחרי לחיצה על שלח.",
  "frozen": "קפוא", "ended": "הסתיים", "live": "חי",
  "File on the Jetson": "קובץ ב-Jetson", "Receiver": "מקבל", "Sender": "שולח", "Picture": "תמונה",
  "size as in the file": "גודל כמו בקובץ", "as is": "כמו שהוא",
  "Starting…": "מתחיל…", "Stopping…": "עוצר…", "Stopped with an error": "נעצר עם שגיאה",
  "Bitrate in": "Bitrate נכנס", "{0} packets/s": "{0} חבילות בשנייה",
  "{0} arrived · {1} keyframes": "{0} הגיעו · {1} keyframes",
  "Lost packets": "חבילות שאבדו", "{0} this second": "{0} בשנייה הזו",
  "{0} too late · {1} duplicates": "{0} מאוחרות מדי · {1} כפולות",
  "between frames, on arrival": "בין פריימים, בהגעה",
  "max {0} · network {1} ms": "מקסימום {0} · רשת {1} ms",
  "Picture freezes": "הקפאות תמונה", "{0} s frozen in all": "{0} שניות קפוא בסך הכול", "{0} decode errors": "{0} שגיאות פענוח",
  "pass {0}": "מעבר {0}", "{0} send drops": "{0} נפילות שליחה", "scale {0}": "סקאלה {0}", "packets": "חבילות",

  // video: what the app answers
  "Bad mode, codec or bitrate.": "מצב, codec או bitrate לא תקינים.",
  "The bitrate must be between 50k and 100M.": "ה-bitrate חייב להיות בין 50k ל-100M.",
  "Bad picture size.": "גודל תמונה לא תקין.",
  "The frame rate must be between 1 and 60 (or as in the file).": "קצב הפריימים חייב להיות בין 1 ל-60 (או כמו בקובץ).",
  "The keyframe interval must be between 0.1 and 30 seconds.": "מרווח ה-keyframe חייב להיות בין 0.1 ל-30 שניות.",
  "DSCP must be between 0 and 63.": "DSCP חייב להיות בין 0 ל-63.",
  "The port must be between 1024 and 65535.": "הפורט חייב להיות בין 1024 ל-65535.",
  "The jitter buffer must be between 0 and 3000 ms.": "ה-jitter buffer חייב להיות בין 0 ל-3000 ms.",
  "A video session is already running.": "סשן וידאו כבר רץ.",
  "Wait for the network setup to finish.": "צריך לחכות שהגדרת הרשת תסתיים.",
  "The Jetson does not answer over SSH.": "ה-Jetson לא עונה ב-SSH.",
  "The video sender on the Jetson is older than this app. Press Deploy on the Jetson page, then send again.": "שולח הווידאו ב-Jetson ישן מהאפליקציה הזו. לחצו Deploy בעמוד Jetson ואז שלחו שוב.",
  "ffmpeg was not found on this PC. Copy the tools\\ffmpeg folder from a PC that has it, or (with internet): winget install --id Gyan.FFmpeg -e": "ffmpeg לא נמצא במחשב הזה. העתיקו את התיקייה tools\\ffmpeg ממחשב שיש בו אותו, או (עם אינטרנט): winget install --id Gyan.FFmpeg -e",
  "The SSH connection to the Jetson was lost.": "חיבור ה-SSH ל-Jetson נותק.",
  // damaged packets
  "Damaged packets": "חבילות פגומות", "Damaged": "פגומות",
  "{0} this second · {1} decode errors": "{0} בשנייה הזו · {1} שגיאות פענוח",
  "{0} of another stream, left out": "{0} מזרם אחר, לא נכללו",
  "Packet size": "גודל חבילה", "{0} bytes": "{0} בתים", "default": "ברירת מחדל", "Bad packet size.": "גודל חבילה לא תקין.",
  "Smaller packets pass a link with a small MTU unsplit": "חבילות קטנות עוברות בלי פיצול בקישור עם MTU קטן",
  "As the Jetson's encoder sent it, before the link": "כפי שהמקודד של ה-Jetson שלח, לפני הקישור", "no copy as sent": "אין עותק כפי שנשלח",
  "The file is too long for a copy as sent (more than 30 MB once encoded): the original window shows the file.": "הקובץ ארוך מדי לעותק כפי שנשלח (יותר מ-30 MB אחרי קידוד): בחלון המקור מוצג הקובץ.",
  "The copy as sent could not be made on the Jetson: the original window shows the file.": "לא הצלחתי ליצור ב-Jetson עותק כפי שנשלח: בחלון המקור מוצג הקובץ.",
  "The copy as sent could not be copied to this PC: the original window shows the file.": "לא הצלחתי להעתיק למחשב את העותק כפי שנשלח: בחלון המקור מוצג הקובץ.",
  "The copy as sent could not be converted on this PC: the original window shows the file.": "לא הצלחתי להמיר במחשב את העותק כפי שנשלח: בחלון המקור מוצג הקובץ.",
  "Pacing": "ריסון קצב", "Bad pacing.": "ריסון קצב לא תקין.",
  "At most this many times the video rate, evenly, instead of one burst per frame, which a narrow radio drops": "לכל היותר פי כך מקצב הווידאו, באופן אחיד, במקום פרץ אחד לכל פריים, שרדיו צר מפיל",
  "paced {0} kbit/s": "בריסון {0} kbit/s", "paced, up to {0} ms waiting": "בריסון, עד {0} ms המתנה", "{0} dropped by the pacing": "{0} נפלו בריסון", "Other stream packets": "חבילות מזרם אחר",
  "{0} out of order": "{0} מחוץ לסדר", "{0} too late": "{0} מאוחרות מדי", "{0} twice": "{0} פעמיים",
  // link check
  "Check the link": "בדיקת קישור", "Link check": "בדיקת קישור",
  "The Jetson sends numbered packets with known contents, and each one is compared here byte by byte": "ה-Jetson שולח חבילות ממוספרות עם תוכן ידוע, וכל אחת מושווית כאן בית אחר בית",
  "Jetson → {0}": "Jetson ← {0}", "{0} of {1} packets arrived": "הגיעו {0} מתוך {1} חבילות", "about {0} s": "כ-{0} שניות",
  "{0} packets of each size, {1} per second.": "{0} חבילות מכל גודל, {1} בשנייה.",
  "Size (bytes)": "גודל (בתים)", "Sent": "נשלחו", "Whole": "שלמות", "Changed": "שונו", "Cut short": "קוצרו",
  "The link changed the contents of {0} packets that still arrived ({1} bytes in all). A video stream counts them as received, and its picture breaks.":
    "הקישור שינה את התוכן של {0} חבילות שבכל זאת הגיעו ({1} בתים בסך הכול). זרם וידאו סופר אותן כהתקבלו, והתמונה נשברת.",
  "{0} packets arrived shorter than they were sent.": "{0} חבילות הגיעו קצרות ממה שנשלחו.",
  "Packets of {0} bytes and larger do not pass: the link carries smaller packets only.": "חבילות של {0} בתים ומעלה לא עוברות: הקישור מעביר רק חבילות קטנות יותר.",
  "{0}% of the packets were lost on the way ({1} of {2}).": "{0}% מהחבילות אבדו בדרך ({1} מתוך {2}).",
  "{0} packets arrived twice.": "{0} חבילות הגיעו פעמיים.", "{0} packets arrived out of order.": "{0} חבילות הגיעו מחוץ לסדר.",
  "{0} packets arrived that were not the check's (changed beyond recognition, or other traffic on the port).": "הגיעו {0} חבילות שאינן של הבדיקה (השתנו עד שלא ניתן לזהות אותן, או תעבורה אחרת בפורט).",
  "Every packet arrived whole and unchanged, at every size.": "כל החבילות הגיעו שלמות וללא שינוי, בכל הגדלים.",
  // link check: what the app answers
  "Stopped.": "נעצר.", "A link check is already running.": "בדיקת קישור כבר רצה.",
  "Stop the video first: both use the same UDP port.": "צריך לעצור קודם את הווידאו: שניהם משתמשים באותו פורט UDP.",
  "Wait for the link check to finish.": "צריך לחכות שבדיקת הקישור תסתיים.",
  "The link check is missing on the Jetson. Press Deploy on the Jetson page, then try again.": "בדיקת הקישור חסרה ב-Jetson. לחצו Deploy בעמוד Jetson ונסו שוב.",
  "The link check took too long and was stopped.": "בדיקת הקישור נמשכה יותר מדי ונעצרה.",
  "The number of packets per size must be between 10 and 2000.": "מספר החבילות לכל גודל חייב להיות בין 10 ל-2000.",
  "The rate must be between 10 and 2000 packets per second.": "הקצב חייב להיות בין 10 ל-2000 חבילות בשנייה.",
  "Bad packet sizes.": "גדלי חבילה לא תקינים.", "Packet sizes must be between 16 and 8000 bytes.": "גדלי החבילות חייבים להיות בין 16 ל-8000 בתים.",
};

// Text with a value in it, as the app sends it (job titles).
const HE_PATTERNS = [
  [/^Packets of another video stream arrive on UDP port (\d+) \((\d+) so far\): .*$/, "חבילות של זרם וידאו אחר מגיעות לפורט UDP ‏$1 ($2 עד עכשיו): שולח קודם עדיין משדר למחשב הזה. הן לא נכללות בתמונה ובמונים."],
  [/^Network setup \((\w+)\)$/, "הגדרת רשת ($1)"],
  [/^Preview changes \((\w+)\)$/, "תצוגה מקדימה ($1)"],
  [/^Deploy: (\w+)$/, "פריסה: $1"],
  [/^This PC does not have the profile's address (\S*)\. Run Setup network first\.$/, "למחשב הזה אין את כתובת הפרופיל $1. הריצו קודם הגדרת רשת."],
  [/^No SSH connection to the Jetson \((.*)\)\.$/, "אין חיבור SSH ל-Jetson ($1)."],
  [/^Copying the file to the Jetson failed \(scp exit (-?\d+)\)\.$/, "העתקת הקובץ ל-Jetson נכשלה (scp החזיר $1)."],
  [/^UDP port (\d+) is in use on this PC\. Close the other video receiver first\.$/, "פורט UDP ‏$1 תפוס במחשב הזה. סגרו קודם את מקבל הווידאו האחר."],
  [/^The sender on the Jetson stopped \(exit code (-?\d+)\)\.$/, "השולח ב-Jetson נעצר (קוד יציאה $1)."],
  [/^The Jetson sends to (.+?), but nothing arrives on UDP port (\d+)\. .*$/, "ה-Jetson שולח אל $1, אבל שום דבר לא מגיע בפורט UDP ‏$2. בדקו שהקישור של הפרופיל הפעיל עובד (עמוד רשת), ושיש כלל בחומת האש לפורט."],
  [/^Could not start(?: the sender)?: (.*)$/, "ההפעלה נכשלה: $1"],
  [/^The link check on the Jetson did not run \(exit code (-?\d+)\)\.$/, "בדיקת הקישור ב-Jetson לא רצה (קוד יציאה $1)."],
  [/^The Jetson's link check ended without its summary \(exit code (-?\d+)\)\.$/, "בדיקת הקישור ב-Jetson הסתיימה בלי הסיכום שלה (קוד יציאה $1)."],
  [/^The link check failed: (.*)$/, "בדיקת הקישור נכשלה: $1"],
];

function t(s, ...args) {
  let r = s;
  if (HE_ON) {
    if (Object.prototype.hasOwnProperty.call(HE, s)) r = HE[s];
    else for (const [re, he] of HE_PATTERNS) if (re.test(s)) { r = s.replace(re, he); break; }
  }
  return args.length ? r.replace(/\{(\d)\}/g, (m, i) => (args[i] === undefined || args[i] === null) ? "" : String(args[i])) : r;
}

// The static text of index.html, once at load (a language change reloads the window).
function translateStatic(root) {
  if (!HE_ON) return;
  const skip = el => !!el.closest("script, style, .mono, .ltr") || (!!el.closest(".console") && !el.closest(".i18n"));
  const walker = document.createTreeWalker(root, NodeFilter.SHOW_TEXT);
  const nodes = [];
  while (walker.nextNode()) nodes.push(walker.currentNode);
  nodes.forEach(n => {
    const key = n.nodeValue.trim();
    if (!key || !n.parentElement || skip(n.parentElement)) return;
    if (Object.prototype.hasOwnProperty.call(HE, key)) n.nodeValue = n.nodeValue.replace(key, HE[key]);
  });
  root.querySelectorAll("[title], [placeholder]").forEach(el => {
    ["title", "placeholder"].forEach(a => {
      const v = el.getAttribute(a);
      if (v && Object.prototype.hasOwnProperty.call(HE, v)) el.setAttribute(a, HE[v]);
    });
  });
}

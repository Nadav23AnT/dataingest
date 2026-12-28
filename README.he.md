# DataIngest

כלי שסורק כוננים ותיקיות רשת, מסנן מקומית את מה שוודאי, משתמש ב-AI רק על מה שהחוקים לא הכריעו, מסדר את מה שנשאר ביער של נושאים, מעלה ל-Cloud Storage ונותן את השאילתות ל-BigQuery.

התיעוד המלא באנגלית: [README.md](README.md).

## הרצה

Windows (PowerShell):

```
.\run.bat
```

Linux:

```
./run.sh
```

להרצה בדפדפן במקום בחלון מוסיפים `--browser`.

## קובץ אחד

```
.\build.bat
```

התוצר הוא `dist\DataIngest.exe`. ב-Linux: `./build.sh`.

## מצב

המסלול המלא נבדק בבדיקות אוטומטיות ומול מודל ואחסון מדומים. מול ספקי AI, Cloud Storage ו-BigQuery אמיתיים הוא עוד לא רץ.

## רוצים לעזור?

דיווחים, תרגומים וקוד יתקבלו בשמחה. הרעיונות הפתוחים (AWS, Azure, מיילים, OCR, Docker ועוד) נמצאים ב-[README](README.md#contributing), וההוראות ב-[CONTRIBUTING.md](CONTRIBUTING.md).

@echo off
cd /d "C:\Users\User\OneDrive\桌面\程式\back"
echo [%date% %time%] 開始每日更新...

echo --- 更新股票與籌碼資料 ---
"C:\Users\User\AppData\Local\Programs\Python\Python313\python.exe" db_updater.py

echo --- 更新 CB 每日市價 ---
"C:\Users\User\AppData\Local\Programs\Python\Python313\python.exe" cb_price_updater.py

echo [%date% %time%] 更新完成。

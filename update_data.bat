@echo off
setlocal
cd /d "%~dp0"

echo [1/3] Syncing latest data from Feishu...
python sync_feishu.py
if errorlevel 1 goto failed

echo.
echo [2/3] Committing data changes...
git add .
if errorlevel 1 goto failed

git diff --cached --quiet
if errorlevel 1 (
  git commit -m "auto update data"
  if errorlevel 1 goto failed
) else (
  echo No file changes detected. Skipping commit.
)

echo.
echo [3/3] Pushing to GitHub...
git push
if errorlevel 1 goto failed

echo.
python -c "print('\u6570\u636e\u5df2\u66f4\u65b0\u5e76\u63a8\u9001\u5230 GitHub\uff01')"
pause
exit /b 0

:failed
echo.
python -c "print('\u6570\u636e\u66f4\u65b0\u6216\u63a8\u9001\u5931\u8d25\uff0c\u8bf7\u67e5\u770b\u4e0a\u65b9\u9519\u8bef\u4fe1\u606f\u3002')"
pause
exit /b 1

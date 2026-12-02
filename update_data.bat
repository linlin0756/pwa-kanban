@echo off
chcp 65001 >nul
setlocal
cd /d "%~dp0"

echo [1/3] 正在从飞书拉取最新数据...
python sync_feishu.py
if errorlevel 1 goto failed

echo.
echo [2/3] 正在提交数据更新...
git add .
if errorlevel 1 goto failed

git diff --cached --quiet
if errorlevel 1 (
  git commit -m "auto update data"
  if errorlevel 1 goto failed
) else (
  echo 没有检测到文件变化，跳过 commit。
)

echo.
echo [3/3] 正在推送到 GitHub...
git push
if errorlevel 1 goto failed

echo.
echo 数据已更新并推送到 GitHub！
pause
exit /b 0

:failed
echo.
echo 数据更新或推送失败，请查看上方错误信息。
pause
exit /b 1

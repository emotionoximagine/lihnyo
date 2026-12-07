@echo off
setlocal EnableDelayedExpansion
chcp 65001 >nul

echo ========================================================
echo         VORTEX TRADING BOT - УСТАНОВЩИК
echo ========================================================
echo.

:: 1. Проверка наличия Python
echo [1/4] Проверка Python...
python --version >nul 2>&1
if %errorlevel% neq 0 (
    echo [!] Python не найден в системе.
    echo Скачивание Python 3.11...
    curl -o python-installer.exe https://www.python.org/ftp/python/3.11.8/python-3.11.8-amd64.exe
    echo Установка Python 3.11 (Пожалуйста, подождите, это может занять несколько минут)...
    start /wait python-installer.exe /quiet InstallAllUsers=1 PrependPath=1 Include_test=0
    
    :: Проверка после установки
    python --version >nul 2>&1
    if !errorlevel! neq 0 (
        echo [X] ОШИБКА: Не удалось автоматически установить Python.
        echo Пожалуйста, скачайте Python с python.org, установите вручную и ОБЯЗАТЕЛЬНО поставьте галочку "Add Python to PATH".
        pause
        exit /b 1
    )
    echo [+] Python успешно установлен.
) else (
    echo [+] Python уже установлен.
)

:: 2. Создание виртуального окружения
echo.
echo [2/4] Настройка виртуального окружения (venv)...
if not exist "venv" (
    python -m venv venv
    if !errorlevel! neq 0 (
        echo [X] ОШИБКА: Не удалось создать виртуальное окружение.
        pause
        exit /b 1
    )
    echo [+] Виртуальное окружение создано.
) else (
    echo [+] Виртуальное окружение уже существует.
)

:: 3. Активация и установка зависимостей
echo.
echo [3/4] Установка библиотек (Scikit-Learn, XGBoost, Pandas...)...
call venv\Scripts\activate.bat
python -m pip install --upgrade pip >nul
pip install -r requirements.txt
if !errorlevel! neq 0 (
    echo [X] ОШИБКА: При установке библиотек возникли проблемы.
    pause
    exit /b 1
)
echo [+] Все зависимости успешно установлены.

:: 4. Создание файла запуска
echo.
echo [4/4] Создание ярлыка запуска...
echo @echo off > run.bat
echo call venv\Scripts\activate.bat >> run.bat
echo python main.py >> run.bat
echo pause >> run.bat
echo [+] Файл run.bat создан.

echo.
echo ========================================================
echo УСТАНОВКА УСПЕШНО ЗАВЕРШЕНА!
echo ========================================================
echo.
echo Чтобы запустить бота, просто дважды кликните по файлу run.bat
echo.
pause

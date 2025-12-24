Запуск (Windows):
1) python -m venv .venv
2) .venv\Scripts\activate
3) pip install -r requirements.txt
4) python app.py

Сборка EXE:
pip install pyinstaller
pyinstaller --noconsole --onefile --add-data "templates;templates" --add-data "static;static" app.py

Готовый файл: dist\app.exe
Админ: admin@local.app / admin123

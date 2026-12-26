# Задачник.

Веб-платформа для репетитора по математике и учеников 9-го и 11-го классов. Дипломный проект по программной инженерии.

Декабрьский MVP: локальный стенд на Django и PostgreSQL. Документы — в [docs](docs/README.md); инструкции помощнику разработки — в [AGENTS.md](AGENTS.md).

## Состояние проекта

Подготовлены каркас Django, модели учётных записей и первая миграция `accounts`. Учитель может зарегистрироваться, войти, создать ученика и сбросить пароль своего ученика. Ученик входит по выданному логину: временный пароль применяется один раз и открывает форму смены на 15 минут. Если сеанс потерян до смены, нужен новый сброс учителем. Учебные функции ещё не реализованы.

## Воспроизведение окружения Python (Windows)

В корне репозитория:

```powershell
py -3.14 -m venv .venv
.\.venv\Scripts\python.exe -m pip install -r requirements.txt
.\.venv\Scripts\python.exe -m pip check
```

## Переменные окружения и PostgreSQL

Локальный сервер — PostgreSQL 17. По умолчанию Django подключается к `zadachnik_dev` на `localhost:5432` пользователем `zadachnik_dev`. Для запуска нужны `DJANGO_SECRET_KEY` и `DB_PASSWORD`. Остальные параметры перечислены в [`.env.example`](.env.example): этот файл служит справочником и автоматически не загружается.

В PowerShell из корня проекта задайте переменные для текущего сеанса. Введённый пароль не отображается и не попадает в историю команд:

```powershell
$env:DJANGO_SECRET_KEY = .\.venv\Scripts\python.exe -c "from django.core.management.utils import get_random_secret_key; print(get_random_secret_key())"
$dbPassword = Read-Host 'Пароль PostgreSQL для zadachnik_dev' -AsSecureString
$env:DB_PASSWORD = [System.Net.NetworkCredential]::new('', $dbPassword).Password
Remove-Variable dbPassword
```

Для нового сеанса переменные нужно задать снова. Если нужен постоянный секретный ключ для сохранения сеансов между перезапусками, передавайте его через локальную конфигурацию запуска PyCharm, которую не добавляете в Git. При необходимости там же настройте `DB_NAME`, `DB_USER`, `DB_HOST`, `DB_PORT` и `DJANGO_ALLOWED_HOSTS`. Для локальной отладки можно явно установить `DJANGO_DEBUG=1`; по умолчанию отладка выключена.

## Проверки и локальный запуск

```powershell
.\.venv\Scripts\python.exe manage.py check
.\.venv\Scripts\python.exe manage.py makemigrations --check --dry-run
.\.venv\Scripts\python.exe manage.py test
```

Тесты создают и удаляют отдельную PostgreSQL-базу `test_zadachnik_dev`. Для обычного запуска тестов роли нужны права на создание базы и подключение к служебной базе `postgres`. Если у роли разработки этих прав нет, используйте отдельное тестовое подключение через переменные окружения. `test_zadachnik_dev` зарезервирована для тестов; хранить там рабочие данные нельзя.

Записывайте учётные записи через менеджер `User`, а роль меняйте через `User.save()`. Создавайте профиль через `Student.objects.create()`; роли и принадлежность проверяются при записи в общей транзакции. Массовое создание профилей и массовое изменение связей отключены, включая `students.add()` с `bulk=True`.

**Только после отдельного подтверждения автора** проверьте подключение и план миграций, затем примените миграции к базе разработки:

```powershell
.\.venv\Scripts\python.exe manage.py migrate --plan
.\.venv\Scripts\python.exe manage.py migrate
.\.venv\Scripts\python.exe manage.py createsuperuser
```

Для локальной проверки страниц со стилями явно включите отладку перед запуском. По умолчанию `DEBUG=False`; в этом режиме обычный `runserver` не раздаёт статику.

```powershell
.\.venv\Scripts\python.exe manage.py findstatic accounts/app.css
$env:DJANGO_DEBUG = '1'
.\.venv\Scripts\python.exe manage.py runserver 127.0.0.1:8000
```

После остановки сервера удалите переменную из текущего сеанса (`Remove-Item Env:DJANGO_DEBUG`). Для удаления просроченных сеансов, записей одноразовых форм и служебных записей ротации используйте `.\.venv\Scripts\python.exe manage.py clearsessions`. Регулярный запуск этой команды в проекте не настроен.

Справочник тем доступен в служебной панели по `http://127.0.0.1:8000/admin/bank/topic/`. Для управления темами штатному администратору нужны активная учётная запись с `role=admin`, `is_staff=True`, `is_superuser=False` и разрешения `bank.view_topic`, `bank.add_topic`, `bank.change_topic`, `bank.delete_topic`. Используемую тему удалить нельзя. Список связанных заданий в панели не показывается.

Пользовательские файлы предусмотрены в `private_media/`, вне `static/`. Публичный маршрут для них не настроен.

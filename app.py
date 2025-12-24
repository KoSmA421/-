import os
import webbrowser
from datetime import datetime, timedelta
from flask import Flask, render_template, request, redirect, url_for, flash, abort
from flask_login import LoginManager, login_user, logout_user, login_required, current_user, UserMixin
from flask_wtf import FlaskForm
from wtforms import StringField, PasswordField, SubmitField, TextAreaField, IntegerField, BooleanField, SelectField
from wtforms.validators import DataRequired, Length

from sqlalchemy import select, or_, func
from sqlalchemy.orm import Session

from db import make_engine, make_session_factory
from models import Base, User, Event, Category, Review, Mark
from services import norm_text, safe_int, email_ok, hash_pwd, check_pwd, parse_interests, map_link

APP_NAME = "ИС ПГМС"
DB_NAME = "events.sqlite3"

class LoginUser(UserMixin):
    def __init__(self, u: User):
        self._u = u

    @property
    def id(self):
        return str(self._u.id)

def create_app():
    app = Flask(__name__)
    app.config["SECRET_KEY"] = os.environ.get("APP_SECRET", "city-events-secret-2025")
    base_dir = os.path.abspath(os.path.dirname(__file__))
    db_path = os.path.join(base_dir, DB_NAME)

    engine = make_engine(db_path)
    Base.metadata.create_all(engine)
    session_factory = make_session_factory(engine)

    login_manager = LoginManager()
    login_manager.login_view = "login"
    login_manager.init_app(app)

    def db() -> Session:
        return session_factory()

    def seed_if_empty():
        with db() as s:
            has_user = s.scalar(select(func.count(User.id)))
            if has_user and has_user > 0:
                return

            admin = User(
                email="admin@local.app",
                password_hash=hash_pwd("admin123"),
                name="Администратор",
                city="",
                interests="",
                is_admin=True,
                notify_enabled=True,
                notify_mode="browser",
                notify_frequency="daily",
            )
            s.add(admin)

            for t in ["Концерты", "Спорт", "Выставки", "Образование", "Семья", "Фестивали"]:
                s.add(Category(title=t))

            s.commit()

    seed_if_empty()

    @login_manager.user_loader
    def load_user(user_id: str):
        with db() as s:
            u = s.get(User, int(user_id))
            return LoginUser(u) if u else None

    def who() -> User | None:
        if not current_user.is_authenticated:
            return None
        return current_user._u

    def admin_only():
        u = who()
        if not u or not u.is_admin:
            abort(403)

    class RegisterForm(FlaskForm):
        email = StringField("Email", validators=[DataRequired(), Length(max=255)])
        name = StringField("Имя", validators=[Length(max=120)])
        city = StringField("Город", validators=[Length(max=120)])
        interests = StringField("Интересы (через запятую)", validators=[Length(max=500)])
        password = PasswordField("Пароль", validators=[DataRequired(), Length(min=6, max=128)])
        submit = SubmitField("Создать аккаунт")

    class LoginForm(FlaskForm):
        email = StringField("Email", validators=[DataRequired(), Length(max=255)])
        password = PasswordField("Пароль", validators=[DataRequired(), Length(min=6, max=128)])
        submit = SubmitField("Войти")

    class ProfileForm(FlaskForm):
        name = StringField("Имя", validators=[Length(max=120)])
        city = StringField("Город", validators=[Length(max=120)])
        interests = StringField("Интересы (через запятую)", validators=[Length(max=500)])
        notify_enabled = BooleanField("Уведомления включены")
        notify_mode = SelectField("Канал", choices=[("browser", "В приложении"), ("email", "Email")])
        notify_frequency = SelectField("Частота", choices=[("daily", "Ежедневно"), ("weekly", "Еженедельно")])
        submit = SubmitField("Сохранить")

    class EventForm(FlaskForm):
        title = StringField("Название", validators=[DataRequired(), Length(max=200)])
        description = TextAreaField("Описание", validators=[Length(max=8000)])
        city = StringField("Город", validators=[Length(max=120)])
        address = StringField("Адрес", validators=[Length(max=200)])
        organizer = StringField("Организатор", validators=[Length(max=200)])
        starts_at = StringField("Дата и время (YYYY-MM-DD HH:MM)", validators=[DataRequired(), Length(max=30)])
        category_id = SelectField("Категория", coerce=int)
        is_free = BooleanField("Бесплатно")
        price = StringField("Стоимость", validators=[Length(max=50)])
        ticket_url = StringField("Ссылка на билеты", validators=[Length(max=500)])
        image_url = StringField("Изображение (URL)", validators=[Length(max=500)])
        video_url = StringField("Видео (URL)", validators=[Length(max=500)])
        age_limit = IntegerField("Возрастное ограничение", default=0)
        submit = SubmitField("Сохранить")

    class ReviewForm(FlaskForm):
        rating = SelectField("Оценка", coerce=int, choices=[(1,"1"),(2,"2"),(3,"3"),(4,"4"),(5,"5")])
        text = TextAreaField("Отзыв", validators=[Length(max=5000)])
        submit = SubmitField("Отправить")

    def parse_dt(dt_str: str) -> datetime | None:
        try:
            return datetime.strptime(dt_str.strip(), "%Y-%m-%d %H:%M")
        except Exception:
            return None

    def calc_rating(event: Event):
        visible = [r for r in event.reviews if not r.is_hidden]
        if not visible:
            return 0.0, 0
        avg = sum(r.rating for r in visible) / len(visible)
        return round(avg, 2), len(visible)

    def reminders_for_user(u: User):
        now = datetime.now()
        soon = now + timedelta(hours=24)
        with db() as s:
            rows = (
                s.execute(
                    select(Event)
                    .join(Mark, Mark.event_id == Event.id)
                    .where(Mark.user_id == u.id)
                    .where(Mark.status == "going")
                )
                .scalars()
                .all()
            )

        res = []
        for e in rows:
            dt = parse_dt(e.starts_at)
            if dt and now <= dt <= soon:
                res.append(e)
        res.sort(key=lambda x: x.starts_at)
        return res[:10]

    @app.get("/")
    def index():
        q = norm_text(request.args.get("q"))
        city = norm_text(request.args.get("city"))
        cat = safe_int(request.args.get("cat"), 0)
        free = request.args.get("free")
        age = safe_int(request.args.get("age"), 0)
        date_from = norm_text(request.args.get("from"))
        date_to = norm_text(request.args.get("to"))

        with db() as s:
            cats = s.execute(select(Category).order_by(Category.title)).scalars().all()
            stmt = select(Event).order_by(Event.starts_at)

            if q:
                like = f"%{q.lower()}%"
                stmt = stmt.where(or_(func.lower(Event.title).like(like), func.lower(Event.description).like(like)))

            if city:
                stmt = stmt.where(func.lower(Event.city) == city.lower())

            if cat:
                stmt = stmt.where(Event.category_id == cat)

            if free == "1":
                stmt = stmt.where(Event.is_free == True)

            if age:
                stmt = stmt.where(Event.age_limit <= age)

            if date_from:
                stmt = stmt.where(Event.starts_at >= date_from)

            if date_to:
                stmt = stmt.where(Event.starts_at <= date_to)

            events = s.execute(stmt).scalars().all()

            u = who()
            reminders = reminders_for_user(u) if u else []
            my_marks = set()
            if u:
                my_marks = set(
                    s.execute(select(Mark.event_id).where(Mark.user_id == u.id)).scalars().all()
                )

            cards = []
            for e in events[:200]:
                avg, cnt = calc_rating(e)
                cards.append({"e": e, "avg": avg, "cnt": cnt, "marked": e.id in my_marks})

        return render_template("index.html", app_name=APP_NAME, cats=cats, cards=cards, q=q, city=city, cat=cat, free=free, age=age, date_from=date_from, date_to=date_to, reminders=reminders)

    @app.route("/register", methods=["GET", "POST"])
    def register():
        form = RegisterForm()
        if form.validate_on_submit():
            email = norm_text(form.email.data).lower()
            pwd = norm_text(form.password.data)
            if not email_ok(email):
                flash("Проверьте email", "danger")
                return render_template("register.html", app_name=APP_NAME, form=form)

            with db() as s:
                exists = s.scalar(select(func.count(User.id)).where(User.email == email))
                if exists and exists > 0:
                    flash("Такой email уже зарегистрирован", "warning")
                    return render_template("register.html", app_name=APP_NAME, form=form)

                u = User(
                    email=email,
                    password_hash=hash_pwd(pwd),
                    name=norm_text(form.name.data),
                    city=norm_text(form.city.data),
                    interests=parse_interests(form.interests.data),
                    is_admin=False,
                    notify_enabled=True,
                    notify_mode="browser",
                    notify_frequency="daily",
                )
                s.add(u)
                s.commit()
                login_user(LoginUser(u))
                return redirect(url_for("index"))

        return render_template("register.html", app_name=APP_NAME, form=form)

    @app.route("/login", methods=["GET", "POST"])
    def login():
        form = LoginForm()
        if form.validate_on_submit():
            email = norm_text(form.email.data).lower()
            pwd = norm_text(form.password.data)
            with db() as s:
                u = s.scalar(select(User).where(User.email == email))
                if not u or not check_pwd(pwd, u.password_hash):
                    flash("Неверный email или пароль", "danger")
                    return render_template("login.html", app_name=APP_NAME, form=form)
                login_user(LoginUser(u))
                return redirect(url_for("index"))
        return render_template("login.html", app_name=APP_NAME, form=form)

    @app.get("/logout")
    @login_required
    def logout():
        logout_user()
        return redirect(url_for("index"))

    @app.route("/profile", methods=["GET", "POST"])
    @login_required
    def profile():
        u = who()
        form = ProfileForm()
        if request.method == "GET":
            form.name.data = u.name
            form.city.data = u.city
            form.interests.data = u.interests
            form.notify_enabled.data = u.notify_enabled
            form.notify_mode.data = u.notify_mode
            form.notify_frequency.data = u.notify_frequency

        if form.validate_on_submit():
            with db() as s:
                uu = s.get(User, u.id)
                uu.name = norm_text(form.name.data)
                uu.city = norm_text(form.city.data)
                uu.interests = parse_interests(form.interests.data)
                uu.notify_enabled = bool(form.notify_enabled.data)
                uu.notify_mode = norm_text(form.notify_mode.data) or "browser"
                uu.notify_frequency = norm_text(form.notify_frequency.data) or "daily"
                s.commit()
            flash("Профиль обновлён", "success")
            return redirect(url_for("profile"))

        return render_template("profile.html", app_name=APP_NAME, form=form)

    @app.get("/event/<int:event_id>")
    def event_view(event_id: int):
        with db() as s:
            e = s.get(Event, event_id)
            if not e:
                abort(404)

            avg, cnt = calc_rating(e)
            u = who()
            mark = None
            if u:
                mark = s.scalar(select(Mark).where(Mark.user_id == u.id, Mark.event_id == e.id))
            can_review = bool(u)
            form = ReviewForm()
            reviews = [r for r in e.reviews if not r.is_hidden]
            reviews.sort(key=lambda r: r.created_at or "", reverse=True)

        return render_template("event_view.html", app_name=APP_NAME, e=e, avg=avg, cnt=cnt, map_url=map_link(e.address), mark=mark.status if mark else "", can_review=can_review, form=form, reviews=reviews)

    @app.post("/event/<int:event_id>/mark")
    @login_required
    def event_mark(event_id: int):
        status = norm_text(request.form.get("status"))
        if status not in {"интересно", "going", ""}:
            status = ""

        u = who()
        with db() as s:
            e = s.get(Event, event_id)
            if not e:
                abort(404)

            m = s.scalar(select(Mark).where(Mark.user_id == u.id, Mark.event_id == e.id))
            if not status:
                if m:
                    s.delete(m)
                    s.commit()
                return redirect(url_for("event_view", event_id=event_id))

            if not m:
                m = Mark(user_id=u.id, event_id=e.id, status=status)
                s.add(m)
            else:
                m.status = status
            s.commit()

        return redirect(url_for("event_view", event_id=event_id))

    @app.post("/event/<int:event_id>/review")
    @login_required
    def event_review(event_id: int):
        form = ReviewForm()
        if not form.validate_on_submit():
            flash("Проверьте данные отзыва", "warning")
            return redirect(url_for("event_view", event_id=event_id))

        u = who()
        rating = int(form.rating.data)
        text = norm_text(form.text.data)

        with db() as s:
            e = s.get(Event, event_id)
            if not e:
                abort(404)

            r = s.scalar(select(Review).where(Review.user_id == u.id, Review.event_id == e.id))
            if not r:
                r = Review(user_id=u.id, event_id=e.id, rating=rating, text=text, is_hidden=False)
                s.add(r)
            else:
                r.rating = rating
                r.text = text
            s.commit()

        flash("Отзыв сохранён", "success")
        return redirect(url_for("event_view", event_id=event_id))

    @app.get("/my")
    @login_required
    def my_events():
        u = who()
        tab = norm_text(request.args.get("tab")) or "all"
        with db() as s:
            rows = (
                s.execute(
                    select(Mark, Event)
                    .join(Event, Event.id == Mark.event_id)
                    .where(Mark.user_id == u.id)
                    .order_by(Event.starts_at)
                )
                .all()
            )
        items = []
        for m, e in rows:
            if tab == "going" and m.status != "going":
                continue
            if tab == "интересно" and m.status != "интересно":
                continue
            items.append({"e": e, "status": m.status, "map_url": map_link(e.address)})
        return render_template("my_events.html", app_name=APP_NAME, items=items, tab=tab)

    @app.get("/admin")
    @login_required
    def admin_home():
        admin_only()
        return redirect(url_for("admin_events"))

    @app.get("/admin/events")
    @login_required
    def admin_events():
        admin_only()
        with db() as s:
            events = s.execute(select(Event).order_by(Event.starts_at.desc())).scalars().all()
        return render_template("admin_categories.html", app_name=APP_NAME, mode="events", events=events)

    @app.route("/admin/event/new", methods=["GET", "POST"])
    @login_required
    def admin_event_new():
        admin_only()
        form = EventForm()
        with db() as s:
            cats = s.execute(select(Category).order_by(Category.title)).scalars().all()
        form.category_id.choices = [(0, "—")] + [(c.id, c.title) for c in cats]
        if request.method == "GET":
            form.is_free.data = True

        if form.validate_on_submit():
            dt = parse_dt(form.starts_at.data)
            if not dt:
                flash("Дата должна быть в формате YYYY-MM-DD HH:MM", "danger")
                return render_template("event_edit.html", app_name=APP_NAME, form=form, title="Новое мероприятие")

            with db() as s:
                e = Event(
                    title=norm_text(form.title.data),
                    description=norm_text(form.description.data),
                    city=norm_text(form.city.data),
                    address=norm_text(form.address.data),
                    organizer=norm_text(form.organizer.data),
                    starts_at=dt.strftime("%Y-%m-%d %H:%M"),
                    category_id=form.category_id.data or None,
                    is_free=bool(form.is_free.data),
                    price=norm_text(form.price.data),
                    ticket_url=norm_text(form.ticket_url.data),
                    image_url=norm_text(form.image_url.data),
                    video_url=norm_text(form.video_url.data),
                    age_limit=safe_int(form.age_limit.data, 0),
                )
                s.add(e)
                s.commit()
            flash("Мероприятие добавлено", "success")
            return redirect(url_for("admin_events"))

        return render_template("event_edit.html", app_name=APP_NAME, form=form, title="Новое мероприятие")

    @app.route("/admin/event/<int:event_id>", methods=["GET", "POST"])
    @login_required
    def admin_event_edit(event_id: int):
        admin_only()
        form = EventForm()
        with db() as s:
            e = s.get(Event, event_id)
            if not e:
                abort(404)
            cats = s.execute(select(Category).order_by(Category.title)).scalars().all()

        form.category_id.choices = [(0, "—")] + [(c.id, c.title) for c in cats]

        if request.method == "GET":
            form.title.data = e.title
            form.description.data = e.description
            form.city.data = e.city
            form.address.data = e.address
            form.organizer.data = e.organizer
            form.starts_at.data = e.starts_at
            form.category_id.data = e.category_id or 0
            form.is_free.data = e.is_free
            form.price.data = e.price
            form.ticket_url.data = e.ticket_url
            form.image_url.data = e.image_url
            form.video_url.data = e.video_url
            form.age_limit.data = e.age_limit

        if form.validate_on_submit():
            dt = parse_dt(form.starts_at.data)
            if not dt:
                flash("Дата должна быть в формате YYYY-MM-DD HH:MM", "danger")
                return render_template("event_edit.html", app_name=APP_NAME, form=form, title="Редактирование")

            with db() as s:
                ee = s.get(Event, event_id)
                ee.title = norm_text(form.title.data)
                ee.description = norm_text(form.description.data)
                ee.city = norm_text(form.city.data)
                ee.address = norm_text(form.address.data)
                ee.organizer = norm_text(form.organizer.data)
                ee.starts_at = dt.strftime("%Y-%m-%d %H:%M")
                ee.category_id = form.category_id.data or None
                ee.is_free = bool(form.is_free.data)
                ee.price = norm_text(form.price.data)
                ee.ticket_url = norm_text(form.ticket_url.data)
                ee.image_url = norm_text(form.image_url.data)
                ee.video_url = norm_text(form.video_url.data)
                ee.age_limit = safe_int(form.age_limit.data, 0)
                s.commit()

            flash("Сохранено", "success")
            return redirect(url_for("admin_events"))

        return render_template("event_edit.html", app_name=APP_NAME, form=form, title="Редактирование")

    @app.post("/admin/event/<int:event_id>/delete")
    @login_required
    def admin_event_delete(event_id: int):
        admin_only()
        with db() as s:
            e = s.get(Event, event_id)
            if e:
                s.delete(e)
                s.commit()
        flash("Удалено", "info")
        return redirect(url_for("admin_events"))

    @app.route("/admin/categories", methods=["GET", "POST"])
    @login_required
    def admin_categories():
        admin_only()
        title = norm_text(request.form.get("title"))
        if request.method == "POST" and title:
            with db() as s:
                exists = s.scalar(select(func.count(Category.id)).where(func.lower(Category.title) == title.lower()))
                if not exists:
                    s.add(Category(title=title))
                    s.commit()
                    flash("Категория добавлена", "success")
                else:
                    flash("Такая категория уже есть", "warning")
            return redirect(url_for("admin_categories"))

        with db() as s:
            cats = s.execute(select(Category).order_by(Category.title)).scalars().all()
        return render_template("admin_categories.html", app_name=APP_NAME, mode="cats", cats=cats)

    @app.post("/admin/categories/<int:cat_id>/delete")
    @login_required
    def admin_category_delete(cat_id: int):
        admin_only()
        with db() as s:
            c = s.get(Category, cat_id)
            if c:
                s.delete(c)
                s.commit()
        flash("Категория удалена", "info")
        return redirect(url_for("admin_categories"))

    @app.get("/admin/users")
    @login_required
    def admin_users():
        admin_only()
        with db() as s:
            users = s.execute(select(User).order_by(User.id.desc())).scalars().all()
        return render_template("admin_users.html", app_name=APP_NAME, users=users)

    @app.post("/admin/users/<int:user_id>/toggle")
    @login_required
    def admin_user_toggle(user_id: int):
        admin_only()
        with db() as s:
            u = s.get(User, user_id)
            if not u:
                abort(404)
            if u.is_admin:
                flash("Администратора нельзя заблокировать этим действием", "warning")
                return redirect(url_for("admin_users"))
            u.password_hash = hash_pwd("blocked-" + datetime.now().strftime("%Y%m%d%H%M%S"))
            s.commit()
        flash("Пользователь сброшен (требует нового пароля через администратора)", "info")
        return redirect(url_for("admin_users"))

    return app

def run_local():
    app = create_app()
    port = 5099
    url = f"http://127.0.0.1:{port}/"
    try:
        webbrowser.open(url)
    except Exception:
        pass
    app.run(host="127.0.0.1", port=port, debug=False, use_reloader=False)

if __name__ == "__main__":
    run_local()

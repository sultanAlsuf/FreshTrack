"""FreshTrack local inventory application and shared launch path."""

import atexit
from collections import Counter
from datetime import date, datetime, timedelta, timezone
import json
import random
import re
import secrets
import sqlite3
import string
from threading import RLock

from apscheduler.schedulers.background import BackgroundScheduler
from flask import (Flask, abort, flash, has_request_context, jsonify, redirect, render_template, request,
                   send_from_directory, url_for)
from flask_login import (LoginManager, UserMixin, current_user, login_required,
                         login_user, logout_user)
from flask_mail import Mail, Message
from flask_sqlalchemy import SQLAlchemy
from flask_wtf.csrf import CSRFProtect
from PIL import Image, ImageOps, UnidentifiedImageError
from sqlalchemy import event, func, or_
from sqlalchemy.engine import Engine
from sqlalchemy.exc import IntegrityError
from werkzeug.security import check_password_hash, generate_password_hash

from config import Config, INSTANCE

app = Flask(__name__, instance_path=str(INSTANCE))
app.config.from_object(Config)
db = SQLAlchemy(app)
login_manager = LoginManager(app)
login_manager.login_view = 'login'
login_manager.login_message_category = 'info'
mail = Mail(app)
CSRFProtect(app)
ALERT_DAYS = 7
alert_lock = RLock()


@event.listens_for(Engine, "connect")
def enable_foreign_keys(connection, _):
    if isinstance(connection, sqlite3.Connection):
        connection.execute("PRAGMA foreign_keys=ON")


def utc_now():
    return datetime.now(timezone.utc).replace(tzinfo=None)


@app.after_request
def private_responses(response):
    response.headers['Referrer-Policy'] = 'no-referrer'
    response.headers['X-Content-Type-Options'] = 'nosniff'
    if request.endpoint != 'static':
        response.headers['Cache-Control'] = 'no-store'
    return response


RECIPE_BLUEPRINTS = [
    {
        "title": "Skillet Stir-Fry",
        "time": "20 minutes",
        "servings": 2,
        "extra": ["olive oil", "garlic", "soy sauce", "black pepper"],
        "steps": [
            "Prep all ingredients into bite-sized pieces so everything cooks evenly.",
            "Heat olive oil in a large skillet over medium-high heat and cook garlic for 30 seconds.",
            "Add the firmer ingredients first, then stir in the remaining ingredients and cook until just tender.",
            "Season with soy sauce, black pepper, and a squeeze of lemon juice.",
            "Serve hot on its own or over rice."
        ],
        "tips": "Start with the hardest vegetables or proteins first, then finish with softer ingredients so nothing overcooks."
    },
    {
        "title": "Comfort Bowl Soup",
        "time": "35 minutes",
        "servings": 4,
        "extra": ["onion", "garlic", "vegetable broth", "mixed herbs"],
        "steps": [
            "Saute onion and garlic in a pot with a little oil until fragrant.",
            "Add the selected ingredients and cook for a few minutes to build flavor.",
            "Pour in vegetable broth, season with herbs, salt, and pepper, then bring to a gentle boil.",
            "Simmer until the ingredients are tender and the broth is flavorful.",
            "Taste, adjust seasoning, and serve warm with bread or rice."
        ],
        "tips": "Blend one cup of the soup and stir it back in if you want a richer texture without cream."
    },
    {
        "title": "Baked Tray Roast",
        "time": "30 minutes",
        "servings": 3,
        "extra": ["olive oil", "paprika", "mixed herbs", "salt"],
        "steps": [
            "Preheat the oven to 200 C and line a baking tray.",
            "Toss the main ingredients with olive oil, paprika, herbs, and salt.",
            "Spread everything out in one layer so the ingredients roast instead of steam.",
            "Bake until golden at the edges, turning once halfway through.",
            "Finish with lemon juice or cheese before serving."
        ],
        "tips": "Give ingredients space on the tray for better caramelization and stronger flavor."
    },
    {
        "title": "Creamy Pasta Toss",
        "time": "25 minutes",
        "servings": 2,
        "extra": ["pasta", "butter", "garlic", "cheese"],
        "steps": [
            "Boil pasta until just al dente and reserve a little pasta water.",
            "Cook garlic in butter over medium heat, then add the selected ingredients and warm through.",
            "Add the drained pasta and a splash of pasta water to bring everything together.",
            "Stir in cheese, black pepper, and herbs until glossy.",
            "Serve immediately while hot and creamy."
        ],
        "tips": "A splash of reserved pasta water helps create a silky sauce without extra cream."
    }
]


def build_local_recipes(raw_ingredients):
    cleaned = []
    seen = set()
    for item in raw_ingredients:
        name = str(item).strip()
        if not name:
            continue
        key = name.lower()
        if key in seen:
            continue
        seen.add(key)
        cleaned.append(name)

    primary = cleaned[:4]
    accent = cleaned[4:7]
    if not primary:
        primary = ["Seasonal vegetables"]

    recipes = []
    for blueprint in random.sample(RECIPE_BLUEPRINTS, k=2):
        extras = [item for item in blueprint["extra"] if item.lower() not in seen]
        recipe_ingredients = primary + accent + extras[:4]
        focus = ", ".join(primary[:2]) if len(primary) > 1 else primary[0]
        title = f"{focus} {blueprint['title']}"
        steps = []
        for step in blueprint["steps"]:
            step_text = step.replace("the selected ingredients", ", ".join(primary))
            steps.append(step_text.replace("the main ingredients", ", ".join(primary)))

        recipes.append({
            "name": title,
            "time": blueprint["time"],
            "servings": blueprint["servings"],
            "ingredients": recipe_ingredients,
            "steps": steps,
            "tips": blueprint["tips"]
        })

    return {"recipes": recipes}


# MODELS


class User(UserMixin, db.Model):
    __tablename__ = 'users'
    id = db.Column(db.Integer, primary_key=True)
    username = db.Column(db.String(50), unique=True, nullable=False)
    email = db.Column(db.String(100), unique=True, nullable=False)
    password_hash = db.Column(db.String(255), nullable=False)
    first_name = db.Column(db.String(50))
    last_name = db.Column(db.String(50))
    phone = db.Column(db.String(20))
    profile_pic = db.Column(db.String(255))
    bio = db.Column(db.Text)
    created_at = db.Column(db.DateTime, default=utc_now)
    last_login = db.Column(db.DateTime)
    is_active = db.Column(db.Boolean, default=True)
    email_notifications = db.Column(db.Boolean, default=False, nullable=False)
    products = db.relationship('Product', backref='owner', lazy=True, cascade='all, delete-orphan')
    notifications = db.relationship('Notification', backref='user', lazy=True, cascade='all, delete-orphan')

    def set_password(self, password):
        self.password_hash = generate_password_hash(password)

    def check_password(self, password):
        return check_password_hash(self.password_hash, password)

    def full_name(self):
        if self.first_name and self.last_name:
            return f"{self.first_name} {self.last_name}"
        return self.username


class Product(db.Model):
    __tablename__ = 'products'
    id = db.Column(db.Integer, primary_key=True)
    user_id = db.Column(db.Integer, db.ForeignKey('users.id'), nullable=False)
    group_id = db.Column(db.Integer, db.ForeignKey('groups_table.id', ondelete='SET NULL'))
    name = db.Column(db.String(100), nullable=False)
    brand = db.Column(db.String(100))
    quantity = db.Column(db.Float, default=1)
    unit = db.Column(db.String(20), default='pcs')
    category = db.Column(db.String(50), nullable=False)
    location = db.Column(db.String(50), nullable=False)
    expiry_date = db.Column(db.Date, nullable=False)
    purchase_date = db.Column(db.Date)
    price = db.Column(db.Float)
    notes = db.Column(db.Text)
    image = db.Column(db.String(255))
    created_at = db.Column(db.DateTime, default=utc_now)
    updated_at = db.Column(db.DateTime, default=utc_now, onupdate=utc_now)

    def days_until_expiry(self):
        return (self.expiry_date - date.today()).days

    def status(self):
        days = self.days_until_expiry()
        if days < 0:
            return 'expired'
        elif days <= 3:
            return 'critical'
        elif days <= ALERT_DAYS:
            return 'warning'
        elif days <= 30:
            return 'soon'
        return 'good'

    def status_label(self):
        s = self.status()
        labels = {'expired': 'Expired', 'critical': 'Critical', 'warning': 'Expiring Soon',
                  'soon': '8–30 days', 'good': 'Over 30 days'}
        return labels.get(s, 'Good')


class GroupTable(db.Model):
    __tablename__ = 'groups_table'
    id = db.Column(db.Integer, primary_key=True)
    name = db.Column(db.String(100), nullable=False)
    description = db.Column(db.Text)
    invite_code = db.Column(db.String(20), unique=True, nullable=False)
    created_by = db.Column(db.Integer, db.ForeignKey('users.id'), nullable=False)
    created_at = db.Column(db.DateTime, default=utc_now)
    members = db.relationship('GroupMember', backref='group', lazy=True, cascade='all, delete-orphan')
    products = db.relationship('Product', backref='group', lazy=True)


class GroupMember(db.Model):
    __tablename__ = 'group_members'
    __table_args__ = (db.UniqueConstraint('group_id', 'user_id', name='uq_membership'),)
    id = db.Column(db.Integer, primary_key=True)
    group_id = db.Column(db.Integer, db.ForeignKey('groups_table.id'), nullable=False)
    user_id = db.Column(db.Integer, db.ForeignKey('users.id'), nullable=False)
    role = db.Column(db.String(20), default='member')
    joined_at = db.Column(db.DateTime, default=utc_now)
    user = db.relationship('User', backref='group_memberships', lazy=True)


class Notification(db.Model):
    __tablename__ = 'notifications'
    __table_args__ = (db.UniqueConstraint('user_id', 'product_id', 'type', 'expiry_date',
                                           name='uq_product_alert'),)
    id = db.Column(db.Integer, primary_key=True)
    expiry_date = db.Column(db.Date)
    emailed = db.Column(db.Boolean, nullable=False, default=False)
    user_id = db.Column(db.Integer, db.ForeignKey('users.id'), nullable=False)
    product_id = db.Column(db.Integer, db.ForeignKey('products.id', ondelete='SET NULL'), nullable=True)
    type = db.Column(db.String(30), default='system')
    title = db.Column(db.String(200), nullable=False)
    message = db.Column(db.Text, nullable=False)
    is_read = db.Column(db.Boolean, default=False)
    created_at = db.Column(db.DateTime, default=utc_now)
    product = db.relationship('Product', lazy=True)


class EmailLog(db.Model):
    __tablename__ = 'email_logs'
    id = db.Column(db.Integer, primary_key=True)
    user_id = db.Column(db.Integer, db.ForeignKey('users.id', ondelete='SET NULL'), nullable=True)
    recipient_email = db.Column(db.String(100), nullable=False)
    subject = db.Column(db.String(200), nullable=False)
    sent_at = db.Column(db.DateTime, default=utc_now)
    status = db.Column(db.String(10), default='sent')


class RecipeHistory(db.Model):
    __tablename__ = 'recipe_history'
    id = db.Column(db.Integer, primary_key=True)
    user_id = db.Column(db.Integer, db.ForeignKey('users.id'), nullable=False)
    ingredients = db.Column(db.Text, nullable=False)
    recipe_response = db.Column(db.Text, nullable=False)
    created_at = db.Column(db.DateTime, default=utc_now)


@login_manager.user_loader
def load_user(user_id):
    return db.session.get(User, int(user_id))


def generate_invite_code():
    return ''.join(secrets.choice(string.ascii_uppercase + string.digits) for _ in range(8))


def visible_products(user_id):
    memberships = db.select(GroupMember.group_id).where(GroupMember.user_id == user_id)
    return Product.query.filter(or_(Product.user_id == user_id, Product.group_id.in_(memberships)))


def notify_target(product, memberships):
    if product is None:
        return None
    if product.user_id == current_user.id:
        return url_for('product_detail', pid=product.id)
    if product.group_id in memberships:
        return url_for('group_detail', gid=product.group_id)
    return None


def save_photo(upload):
    if not upload or not upload.filename:
        return None
    try:
        with Image.open(upload.stream, formats=['JPEG', 'PNG', 'GIF', 'WEBP']) as image:
            if image.width * image.height > 16000000:
                raise ValueError("Image dimensions are too large.")
            photo = ImageOps.exif_transpose(image).convert('RGB')
            photo.thumbnail((1280, 1280))
    except (OSError, Image.DecompressionBombError, UnidentifiedImageError, SyntaxError):
        raise ValueError("Choose a valid JPEG, PNG, GIF or WebP photo.") from None
    folder = app.config['UPLOAD_FOLDER']
    folder.mkdir(parents=True, exist_ok=True)
    name = secrets.token_hex(16) + '.jpg'
    photo.save(folder / name, 'JPEG', quality=88)
    return name


@app.get('/photos/<name>')
@login_required
def photo(name):
    owner_ids = db.select(GroupMember.user_id).where(
        GroupMember.group_id.in_(db.select(GroupMember.group_id).where(
            GroupMember.user_id == current_user.id)))
    avatar = User.query.filter(User.profile_pic == name, or_(
        User.id == current_user.id, User.id.in_(owner_ids))).first()
    if avatar is None and not visible_products(current_user.id).filter_by(image=name).first():
        abort(404)
    return send_from_directory(app.config['UPLOAD_FOLDER'], name)


def mail_available():
    cfg = app.config
    return bool(cfg['MAIL_ENABLED'] and not cfg['MAIL_SUPPRESS_SEND']
                and cfg['MAIL_SERVER'] and cfg['MAIL_DEFAULT_SENDER']
                and bool(cfg['MAIL_USERNAME']) == bool(cfg['MAIL_PASSWORD']))


def send_expiry_email(user, products):
    if not user.email_notifications or not mail_available():
        return 'disabled'
    if not products:
        return 'empty'
    subject = 'FreshTrack expiry reminder'
    try:
        body = render_template('emails/expiry_alert.html', user=user,
                               products_expiring=[p for p in products if p.days_until_expiry() >= 0],
                               products_expired=[p for p in products if p.days_until_expiry() < 0])
        mail.send(Message(subject, recipients=[user.email], html=body))
        status = 'sent'
    except Exception:
        app.logger.warning("Expiry mail could not be delivered. Check the mail configuration.")
        status = 'failed'
    db.session.add(EmailLog(user_id=user.id, recipient_email=user.email,
                            subject=subject, status=status))
    return status


def due_products(user_id):
    cutoff = date.today() + timedelta(days=ALERT_DAYS)
    return visible_products(user_id).filter(Product.expiry_date <= cutoff).order_by(
        Product.expiry_date, Product.id)


def refresh_alerts(product_id=None, user_id=None):
    """One current alert per recipient/item. Reading it never resets mail delivery."""
    with alert_lock:
        users = User.query.filter_by(is_active=True)
        if user_id is not None:
            users = users.filter_by(id=user_id)
        for user in users.all():
            due = due_products(user.id)
            existing = Notification.query.filter_by(user_id=user.id).filter(
                Notification.type.in_(['expiring_soon', 'expired']))
            if product_id is not None:
                due = due.filter_by(id=product_id)
                existing = existing.filter_by(product_id=product_id)
            alerts = {(n.product_id, n.expiry_date, n.type): n for n in existing}
            pending = []
            for product in due:
                expired = product.days_until_expiry() < 0
                kind = 'expired' if expired else 'expiring_soon'
                key = (product.id, product.expiry_date, kind)
                alert = alerts.pop(key, None)
                if alert is None:
                    alert = Notification(user_id=user.id, product_id=product.id,
                                         expiry_date=product.expiry_date, type=kind)
                    db.session.add(alert)
                verb = 'expired' if expired else 'expires'
                alert.title = f'{product.name} {verb} on {product.expiry_date}'
                alert.message = f'{product.name} {verb} on {product.expiry_date:%b %d, %Y}.'
                if not alert.emailed:
                    pending.append((alert, product))
            for old in alerts.values():
                db.session.delete(old)
            if pending and send_expiry_email(user, [p for _, p in pending]) == 'sent':
                for alert, _ in pending:
                    alert.emailed = True
            db.session.commit()


def check_expiries():
    with app.app_context():
        refresh_alerts()


scheduler = BackgroundScheduler()
scheduler.add_job(check_expiries, 'interval', hours=12, max_instances=1, coalesce=True)


def init_scheduler():
    if not scheduler.running:
        check_expiries()
        scheduler.start()


def shutdown_scheduler():
    if scheduler.running:
        scheduler.shutdown()

atexit.register(shutdown_scheduler)


# ROUTES


@app.route('/')
def landing():
    return render_template('landing.html')


@app.route('/register', methods=['GET', 'POST'])
def register():
    if current_user.is_authenticated:
        return redirect(url_for('dashboard'))
    if request.method == 'POST':
        username = request.form.get('username', '').strip()
        email = request.form.get('email', '').strip()
        password = request.form.get('password')
        confirm = request.form.get('confirm_password')
        first_name = request.form.get('first_name', '').strip()
        last_name = request.form.get('last_name', '').strip()
        phone = request.form.get('phone', '').strip()

        if not valid_account(username, email, first_name, last_name, phone) or not password:
            flash('Check your name, username, email and password.', 'danger')
            return render_template('auth/register.html')
        if password != confirm:
            flash('Passwords do not match.', 'danger')
            return render_template('auth/register.html')
        if len(password) < 8:
            flash('Password must be at least 8 characters.', 'danger')
            return render_template('auth/register.html')
        if User.query.filter_by(username=username).first():
            flash('Username already taken.', 'danger')
            return render_template('auth/register.html')
        if User.query.filter_by(email=email).first():
            flash('Email already registered.', 'danger')
            return render_template('auth/register.html')

        user = User(username=username, email=email, first_name=first_name,
                    last_name=last_name, phone=phone)
        user.set_password(password)
        db.session.add(user)
        db.session.commit()
        flash('Account created! Please login.', 'success')
        return redirect(url_for('login'))
    return render_template('auth/register.html')


@app.route('/login', methods=['GET', 'POST'])
def login():
    if current_user.is_authenticated:
        return redirect(url_for('dashboard'))
    if request.method == 'POST':
        identifier = request.form.get('identifier', '').strip()
        password = request.form.get('password')
        remember = request.form.get('remember') == 'on'

        user = User.query.filter(
            (User.email == identifier) | (User.username == identifier)
        ).first()

        if user and password and user.check_password(password):
            if not user.is_active:
                flash('Account is deactivated.', 'danger')
                return render_template('auth/login.html')
            user.last_login = utc_now()
            db.session.commit()
            login_user(user, remember=remember)

            flash(f'Welcome back, {user.first_name or user.username}!', 'success')
            return redirect(url_for('dashboard'))
        flash('Invalid credentials. Please try again.', 'danger')
    return render_template('auth/login.html')


@app.post('/logout')
@login_required
def logout():
    logout_user()
    flash('You have been logged out.', 'info')
    return redirect(url_for('landing'))


@app.route('/dashboard')
@login_required
def dashboard():
    today = date.today()
    total = Product.query.filter_by(user_id=current_user.id).count()
    expired = Product.query.filter(Product.user_id == current_user.id,
                                   Product.expiry_date < today).count()
    expiring_soon = Product.query.filter(Product.user_id == current_user.id,
                                         Product.expiry_date >= today,
                                         Product.expiry_date <= today + timedelta(days=ALERT_DAYS)).count()
    good = total - expired - expiring_soon

    recent = Product.query.filter_by(user_id=current_user.id).order_by(
        Product.expiry_date.asc()).limit(5).all()

    unread_count = Notification.query.filter_by(user_id=current_user.id, is_read=False).count()
    recent_notifs = Notification.query.filter_by(user_id=current_user.id).order_by(
        Notification.created_at.desc()).limit(5).all()

    # Category breakdown
    cat_data = db.session.query(Product.category, func.count(Product.id)).filter_by(
        user_id=current_user.id).group_by(Product.category).all()

    location_data = db.session.query(Product.location, func.count(Product.id)).filter_by(
        user_id=current_user.id).group_by(Product.location).all()

    groups = db.session.query(GroupTable).join(GroupMember).filter(
        GroupMember.user_id == current_user.id).all()

    return render_template('dashboard.html',
        total=total, expired=expired, expiring_soon=expiring_soon, good=good,
        recent=recent, unread_count=unread_count, recent_notifs=recent_notifs,
        cat_data=cat_data, location_data=location_data, groups=groups, today=today)


# Products


@app.route('/products')
@login_required
def products():
    search = request.args.get('search', '')
    filter_by = request.args.get('filter', 'all')
    category = request.args.get('category', 'all')
    location = request.args.get('location', 'all')
    today = date.today()

    q = Product.query.filter_by(user_id=current_user.id)
    if search:
        q = q.filter(Product.name.ilike(f'%{search}%'))
    if filter_by == 'expired':
        q = q.filter(Product.expiry_date < today)
    elif filter_by == 'expiring_soon':
        q = q.filter(Product.expiry_date >= today, Product.expiry_date <= today + timedelta(days=ALERT_DAYS))
    elif filter_by == 'this_month':
        q = q.filter(Product.expiry_date > today + timedelta(days=ALERT_DAYS),
                     Product.expiry_date <= today + timedelta(days=30))
    elif filter_by == 'good':
        q = q.filter(Product.expiry_date > today + timedelta(days=30))

    if category != 'all':
        q = q.filter(Product.category == category)
    if location != 'all':
        q = q.filter(Product.location == location)

    items = q.order_by(Product.expiry_date.asc()).all()
    categories = db.session.query(Product.category).filter_by(user_id=current_user.id).distinct().all()
    locations = db.session.query(Product.location).filter_by(user_id=current_user.id).distinct().all()

    return render_template('products/list.html', products=items, search=search,
                           filter_by=filter_by, category=category, location=location,
                           categories=[c[0] for c in categories],
                           locations=[l[0] for l in locations], today=today)


def valid_account(username, email, first, last, phone):
    return (1 <= len(username) <= 50 and '@' not in username and len(email) <= 100
            and re.fullmatch(r'[^@\s]+@[^@\s]+\.[^@\s]+', email)
            and 1 <= len(first) <= 50 and 1 <= len(last) <= 50 and len(phone) <= 20)


def product_fields(groups):
    form = request.form
    group_id = form.get('group_id') or None
    if group_id and group_id not in {str(group.id) for group in groups}:
        raise ValueError("Choose a group you belong to.")
    fields = {}
    for key, limit in [('name', 100), ('category', 50), ('location', 50),
                       ('brand', 100), ('unit', 20), ('notes', 4000)]:
        value = form.get(key, '').strip()
        if len(value) > limit or (not value and key in ('name', 'location', 'category')):
            raise ValueError(f"Check the {key} field.")
        fields[key] = value
    fields['unit'] = fields['unit'] or 'pcs'
    fields['group_id'] = int(group_id) if group_id else None
    try:
        expiry = date.fromisoformat(form.get('expiry_date', ''))
        purchase = date.fromisoformat(form['purchase_date']) if form.get('purchase_date') else None
        price = float(form['price']) if form.get('price') else None
        quantity = float(form.get('quantity') or '1')
        if not (0 < quantity < 1e9) or (price is not None and not 0 <= price < 1e9):
            raise ValueError
        if expiry.year < 1000 or (purchase and purchase.year < 1000):
            raise ValueError
    except (ValueError, OverflowError):
        raise ValueError("Check the expiry date, purchase date, quantity and price.") from None
    fields.update(expiry_date=expiry, purchase_date=purchase, price=price, quantity=quantity)
    photo_name = save_photo(request.files.get('image'))
    if photo_name:
        fields['image'] = photo_name
    return fields


def product_form(product=None):
    groups = GroupTable.query.join(GroupMember).filter(GroupMember.user_id == current_user.id).all()
    template = 'products/edit.html' if product else 'products/add.html'
    if request.method == 'POST':
        try:
            fields = product_fields(groups)
        except ValueError as exc:
            flash(str(exc), 'danger')
            return render_template(template, groups=groups, product=product), 400
        if product is None:
            product = Product(user_id=current_user.id)
            db.session.add(product)
        for key, value in fields.items():
            setattr(product, key, value)
        db.session.commit()
        refresh_alerts(product_id=product.id)
        flash('Product saved.', 'success')
        return redirect(url_for('products'))
    return render_template(template, groups=groups, product=product)


@app.route('/products/add', methods=['GET', 'POST'])
@login_required
def add_product():
    return product_form()


@app.route('/products/edit/<int:pid>', methods=['GET', 'POST'])
@login_required
def edit_product(pid):
    product = Product.query.filter_by(id=pid, user_id=current_user.id).first_or_404()
    return product_form(product)


@app.route('/products/delete/<int:pid>', methods=['POST'])
@login_required
def delete_product(pid):
    product = Product.query.filter_by(id=pid, user_id=current_user.id).first_or_404()
    name = product.name
    Notification.query.filter_by(product_id=pid).delete()
    db.session.delete(product)
    db.session.commit()
    flash(f'"{name}" deleted.', 'success')
    return redirect(url_for('products'))


@app.route('/products/<int:pid>')
@login_required
def product_detail(pid):
    product = Product.query.filter_by(id=pid, user_id=current_user.id).first_or_404()
    return render_template('products/detail.html', product=product)


# Notifications


@app.route('/notifications')
@login_required
def notifications():
    notifs = Notification.query.filter_by(user_id=current_user.id).order_by(
        Notification.created_at.desc()).all()
    memberships = {m.group_id for m in GroupMember.query.filter_by(user_id=current_user.id)}
    targets = {n.id: notify_target(n.product, memberships) for n in notifs}
    return render_template('notifications.html', notifications=notifs, targets=targets)


@app.post('/notifications/read')
@login_required
def read_all():
    Notification.query.filter_by(user_id=current_user.id, is_read=False).update({'is_read': True})
    db.session.commit()
    return redirect(url_for('notifications'))


@app.route('/notifications/mark_read/<int:nid>', methods=['POST'])
@login_required
def mark_notification_read(nid):
    n = Notification.query.filter_by(id=nid, user_id=current_user.id).first_or_404()
    n.is_read = True
    db.session.commit()
    return jsonify({'success': True})


@app.route('/notifications/unread_count')
@login_required
def unread_count():
    count = Notification.query.filter_by(user_id=current_user.id, is_read=False).count()
    return jsonify({'count': count})


@app.post('/test-email')
@login_required
def test_email():
    outcome = send_expiry_email(current_user, due_products(current_user.id).all())
    messages = {
        'sent': ('Test message accepted by the mail server.', 'success'),
        'failed': ('Mail delivery failed. Check the local mail configuration.', 'danger'),
        'disabled': ('Mail is disabled or incomplete. Check server and profile settings.', 'warning'),
        'empty': ('No products are expired or due within seven days.', 'info'),
    }
    db.session.commit()
    flash(*messages[outcome])
    return redirect(url_for('profile'))


# Profile


@app.route('/profile', methods=['GET', 'POST'])
@login_required
def profile():
    if request.method == 'POST':
        current_user.first_name = request.form.get('first_name', '').strip()
        current_user.last_name = request.form.get('last_name', '').strip()
        current_user.phone = request.form.get('phone', '').strip()
        current_user.bio = request.form.get('bio', '').strip()
        current_user.email_notifications = request.form.get('email_notifications') == 'on'

        new_email = request.form.get('email', '').strip()
        if not valid_account(current_user.username, new_email, current_user.first_name,
                             current_user.last_name, current_user.phone):
            flash('Check your name, email and phone details.', 'danger')
            return redirect(url_for('profile'))
        if new_email and new_email != current_user.email:
            if User.query.filter_by(email=new_email).first():
                flash('Email already in use.', 'danger')
                return redirect(url_for('profile'))
            current_user.email = new_email

        # Password change
        cur_pass = request.form.get('current_password')
        new_pass = request.form.get('new_password')
        if new_pass and not cur_pass:
            flash('Enter your current password to set a new one.', 'danger')
            return redirect(url_for('profile'))
        if cur_pass and new_pass:
            if not current_user.check_password(cur_pass):
                flash('Current password is incorrect.', 'danger')
                return redirect(url_for('profile'))
            if len(new_pass) < 8:
                flash('New password must be at least 8 characters.', 'danger')
                return redirect(url_for('profile'))
            current_user.set_password(new_pass)
            flash('Password updated!', 'success')

        try:
            picture = save_photo(request.files.get('profile_pic'))
        except ValueError as exc:
            flash(str(exc), 'danger')
            return redirect(url_for('profile'))
        if picture:
            current_user.profile_pic = picture


        db.session.commit()
        flash('Profile updated!', 'success')
        return redirect(url_for('profile'))

    stats = {
        'total': Product.query.filter_by(user_id=current_user.id).count(),
        'expired': Product.query.filter(Product.user_id == current_user.id,
                                        Product.expiry_date < date.today()).count(),
        'groups': GroupMember.query.filter_by(user_id=current_user.id).count()
    }
    return render_template('profile.html', stats=stats)


# Groups


@app.route('/groups')
@login_required
def groups():
    my_groups = db.session.query(GroupTable).join(GroupMember).filter(
        GroupMember.user_id == current_user.id).all()
    return render_template('groups/list.html', groups=my_groups)


@app.route('/groups/create', methods=['GET', 'POST'])
@login_required
def create_group():
    if request.method == 'POST':
        name = request.form.get('name', '').strip()
        description = request.form.get('description', '').strip()
        if not name or len(name) > 100:
            flash('Use a group name between 1 and 100 characters.', 'danger')

            return render_template('groups/create.html')

        invite_code = generate_invite_code()
        while GroupTable.query.filter_by(invite_code=invite_code).first():
            invite_code = generate_invite_code()

        group = GroupTable(name=name, description=description,
                           invite_code=invite_code, created_by=current_user.id)
        db.session.add(group)
        db.session.flush()
        member = GroupMember(group_id=group.id, user_id=current_user.id, role='admin')
        db.session.add(member)
        db.session.commit()
        flash(f'Group "{name}" created! Invite code: {invite_code}', 'success')
        return redirect(url_for('groups'))
    return render_template('groups/create.html')


@app.route('/groups/join', methods=['POST'])
@login_required
def join_group():
    code = request.form.get('invite_code', '').strip().upper()
    group = GroupTable.query.filter_by(invite_code=code).first()
    if not group:
        flash('Invalid invite code.', 'danger')
        return redirect(url_for('groups'))
    existing = GroupMember.query.filter_by(group_id=group.id, user_id=current_user.id).first()
    if existing:
        flash('You are already a member.', 'info')
        return redirect(url_for('groups'))
    member = GroupMember(group_id=group.id, user_id=current_user.id)
    db.session.add(member)
    try:
        db.session.commit()
    except IntegrityError:
        db.session.rollback()
        flash('Membership could not be added. Check your groups.', 'warning')
        return redirect(url_for('groups'))
    refresh_alerts(user_id=current_user.id)
    flash(f'Joined group "{group.name}"!', 'success')
    return redirect(url_for('groups'))


@app.route('/groups/<int:gid>')
@login_required
def group_detail(gid):
    membership = GroupMember.query.filter_by(group_id=gid, user_id=current_user.id).first_or_404()
    group = db.get_or_404(GroupTable, gid)
    products = Product.query.filter_by(group_id=gid).order_by(Product.expiry_date.asc()).all()
    counts = Counter(p.status() for p in products)
    return render_template('groups/detail.html', group=group, products=products,
                           counts=counts, membership=membership, today=date.today())


@app.route('/groups/<int:gid>/leave', methods=['POST'])
@login_required
def leave_group(gid):
    membership = GroupMember.query.filter_by(group_id=gid, user_id=current_user.id).first_or_404()
    if membership.group.created_by == current_user.id:
        flash('As the owner, delete the group to close it.', 'warning')
        return redirect(url_for('groups'))
    Product.query.filter_by(group_id=gid, user_id=current_user.id).update({'group_id': None})
    db.session.delete(membership)
    db.session.commit()
    refresh_alerts()

    flash('Left group.', 'info')
    return redirect(url_for('groups'))


@app.route('/groups/<int:gid>/delete', methods=['POST'])
@login_required
def delete_group(gid):
    group = GroupTable.query.filter_by(id=gid, created_by=current_user.id).first_or_404()
    db.session.delete(group)
    db.session.commit()
    refresh_alerts()
    flash('Group deleted.', 'success')
    return redirect(url_for('groups'))


# Recipes


@app.route('/recipes', methods=['GET', 'POST'])
@login_required
def recipes():
    today = date.today()
    all_products = Product.query.filter(
        Product.user_id == current_user.id,
        Product.expiry_date >= today
    ).order_by(Product.expiry_date.asc()).all()

    critical = [p for p in all_products if p.status() == 'critical']
    warning  = [p for p in all_products if p.status() == 'warning']
    soon     = [p for p in all_products if p.status() == 'soon']
    good     = [p for p in all_products if p.status() == 'good']

    history = RecipeHistory.query.filter_by(user_id=current_user.id).order_by(
        RecipeHistory.created_at.desc()).limit(5).all()
    return render_template('recipes.html',
        expiring_products=all_products,
        critical=critical, warning=warning, soon=soon, good=good,
        history=history)


@app.route('/recipes/generate', methods=['POST'])
@login_required
def generate_recipes():
    data = request.get_json(silent=True)
    ingredients = data.get('ingredients') if isinstance(data, dict) else None
    if (not isinstance(ingredients, list) or not ingredients or len(ingredients) > 7
            or not all(isinstance(item, str) and 0 < len(item.strip()) <= 100
                       for item in ingredients)):
        return jsonify(error='Select between one and seven ingredients.'), 400
    recipes_data = build_local_recipes(ingredients)
    record = RecipeHistory(user_id=current_user.id, ingredients=', '.join(ingredients),
                           recipe_response=json.dumps(recipes_data))
    db.session.add(record)
    db.session.commit()
    return jsonify(recipes_data)


@app.context_processor
def inject_globals():
    if has_request_context() and current_user.is_authenticated:
        unread = Notification.query.filter_by(user_id=current_user.id, is_read=False).count()
        return {'unread_notifications': unread}
    return {'unread_notifications': 0}


@app.errorhandler(404)
def not_found(e):
    return render_template('errors/404.html'), 404


@app.errorhandler(500)
def server_error(e):
    db.session.rollback()
    return render_template('errors/500.html'), 500


def main():
    with app.app_context():
        db.create_all()
    init_scheduler()
    try:
        app.run(host='127.0.0.1', port=5000, debug=False, use_reloader=False, load_dotenv=False)
    finally:
        shutdown_scheduler()


if __name__ == '__main__':
    main()

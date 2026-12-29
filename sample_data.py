"""Optional demonstration data for an empty, local SQLite installation."""

from datetime import date, timedelta
from getpass import getpass

from sqlalchemy import inspect

from app import (GroupMember, GroupTable, Product, User, app, db,
                 generate_invite_code, refresh_alerts)


def seed(password):
    """Create a single synthetic household. Refuse a nonempty or external database."""
    if app.config['SQLALCHEMY_DATABASE_URI'] not in ('sqlite:///freshtrack.db', 'sqlite:///:memory:'):
        raise ValueError("Demo data requires the default local SQLite database.")
    if len(password) < 12:
        raise ValueError("Choose a demo password of at least 12 characters.")
    tables = set(inspect(db.engine).get_table_names())
    if tables - set(db.metadata.tables):
        raise ValueError("This database contains other tables. Nothing was changed.")
    for table in db.metadata.sorted_tables:
        if table.name in tables and db.session.execute(db.select(table).limit(1)).first():
            raise ValueError("This database already contains data. Nothing was changed.")
    db.create_all()
    users = []
    for username, label in [('demo_owner', 'Owner'), ('demo_member', 'Member')]:
        user = User(username=username, first_name='Demo', last_name=label,
                    email=f'{username}@example.test', email_notifications=False)
        user.set_password(password)
        db.session.add(user)
        users.append(user)
    db.session.flush()
    owner, member = users
    group = GroupTable(name='Shared kitchen', created_by=owner.id,
                       invite_code=generate_invite_code())
    db.session.add(group)
    db.session.flush()
    db.session.add_all([
        GroupMember(group_id=group.id, user_id=owner.id, role='admin'),
        GroupMember(group_id=group.id, user_id=member.id),
    ])
    for user, name, category, days, shared in [
        (owner, 'Spinach', 'Vegetables', 2, True),
        (owner, 'Tomatoes', 'Vegetables', 7, True),
        (owner, 'Rice', 'Grains', 45, False),
        (member, 'Apples', 'Fruits', 12, True),
        (member, 'Yogurt', 'Dairy', -1, True),
    ]:
        db.session.add(Product(user_id=user.id, group_id=group.id if shared else None,
                               name=name, category=category,
                               location='Pantry' if category == 'Grains' else 'Fridge',
                               expiry_date=date.today() + timedelta(days=days)))
    db.session.commit()
    refresh_alerts()


if __name__ == '__main__':
    with app.app_context():
        try:
            seed(getpass('New demo-only password (12+ characters, hidden): '))
        except ValueError as exc:
            raise SystemExit(str(exc)) from None
    print("Demo ready. Sign in as demo_owner or demo_member with your chosen password.")
